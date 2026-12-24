import asyncio
import copy
import json
import uuid
import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from backend.db import schema as t
from backend.agent_store import AgentStore,now
from backend.db.store import key
from backend.agent_contracts import CheckDraft,Assessment
from backend.duration_contracts import DurationProposal
from backend.duration_service import DurationService
from backend.learning_agents import LearningAgents
from backend.app import ChatReply,PlanReply
from backend.test_mysql import engine,store,save,notebook
from backend.test_learning_agents import setup,request,Model,run


@pytest.fixture(autouse=True)
def isolate_synthetic_teaching_source_from_knowledge_rag(monkeypatch):
    # These tests exercise timing/history with a synthetic teacher and the literal
    # source "测试原文". Retrieval relevance is tested separately; a genuine RAG
    # rejection here prevents the timing workflow from ever reaching its checks.
    # Direct DurationService.retrieve calls still use real BM25/Chroma/SQL.
    monkeypatch.setattr('backend.knowledge_rag.prepare_source',lambda body,store:
        (body.source,{'status':'sufficient','fixture':'synthetic_timing_material'}))


def proposal(**changes):
    return DurationProposal(**({'goal':'Python入门','domain':'Python','topic':'入门','difficulty':'introductory',
        'foundation':'beginner','initialLow':30,'initialHigh':60,'reason':'缺少个人历史依据'}|changes))


def historical_session(store):
    remote=store.read();book=remote['notebook'];historic=copy.deepcopy(book['current']);historic['id']=uuid.uuid4().hex
    book['archive'].append(historic);save(store,book,remote['revision'])
    return historic['id']


def confirm_final_clock(store,seconds,effective,waiting=0):
    remote=store.read();book=remote['notebook'];current=book['current']
    current['active']=False;current['seconds']=seconds
    current['studyTiming']={'basis':'foreground-including-wait-v2','effectiveSeconds':effective,
        'waitingSeconds':waiting,'hiddenSeconds':seconds-effective,'unclassifiedSeconds':0,
        'waiting':False,'hidden':False}
    save(store,book,remote['revision'])


def clean_current(store):
    # The archive fixture intentionally contains a manual correction. Start a
    # separate clean task so completion eligibility does not bypass that history.
    remote=store.read();book=notebook();book['current']['corrections']=[]
    book['archive']=[*remote['notebook']['archive'],remote['notebook']['current']]
    save(store,book,remote['revision'])
    return book['current']


def seed_record(service,sid,seconds=120,eligible=True,task=None):
    check=service.create_check(sid,'concept','a'*64,CheckDraft(question='说明比较',criteria=['解释比较'],sourceQuote='测试原文'))
    _,token,_=service.claim_check(check['id'],sid,'concept','a'*64,'PRIVATE 原始答案：比较')
    assessment=Assessment(checkId=check['id'],topicId='concept',status='passed',coverage=1,basis='source',
        items=[{'index':0,'met':True,'quote':'比较','reason':'明确原话'}],criticalError=False,feedback='通过当前标准')
    service.finish_check(check['id'],token,assessment.model_dump())
    identity=key(service.learner,check['id'],'learning-record')
    with service.engine.begin() as db:
        db.execute(t.learning_records.insert().values(id=identity,learner_id=service.learner,conversation_id=sid,
            check_id=check['id'],topic_id='concept',goal='Python入门',topic='变量',task_kind='learning',
            specification=(task or proposal()).model_dump()|{'scope':'task'},difficulty='introductory',
            elapsed_seconds=seconds+30,effective_seconds=seconds,elapsed_duration=seconds+30,effective_duration=seconds,
            timing_basis='foreground-including-wait-v2',timing_valid=True,completed=True,eligible=eligible,disputed=False,
            answer='PRIVATE 原始答案：比较',assessment=assessment.model_dump(),created_ms=now()-100))
    return identity


def test_asking_duration_uses_model_without_history_and_continues_new_task(setup):
    service,current=setup;model=Model()
    result=run(service,model,request(current,'学习 Python 需要多久？',task=False))
    assert result.durationForecast.basis=='model-initial'
    assert '缺少个人历史依据' in result.durationForecast.reason
    assert result.agentRole=='teacher' and result.plan


@pytest.mark.parametrize('goal', ['学习数据库增删改查操作','我想学数据库事务','请教我学习摄影构图','学习线性代数'])
def test_general_learning_goal_forecasts_before_planning(setup,goal):
    class GoalModel(Model):
        async def complete(self,messages,schema):
            result=await super().complete(messages,schema)
            if schema is ChatReply and result.checkDraft:
                result.checkDraft.sourceQuote=''  # No uploaded material in this scenario.
            return result
    service,current=setup;model=GoalModel()
    result=run(service,model,request(current,goal,task=False,source=''))
    assert result.durationForecast and result.durationForecast.basis=='model-initial'
    assert result.curriculum and result.learningFlow
    assert [schema for _,schema in model.calls][:2]==[DurationProposal,PlanReply]
    assert result.learningFlow.durationForecast==result.durationForecast


@pytest.mark.parametrize('text', ['你好','数据库的增删改查是什么？','学习目标是什么意思？','我不想学数据库','继续','学习','学习多久？'])
def test_questions_and_continuations_are_not_new_learning_goals(text):
    from backend.learning_agents import learning_goal
    assert not learning_goal(text)


@pytest.mark.parametrize('operations',['add-subtract','multiply-divide'])
def test_arithmetic_reuses_forecast_spec_without_second_teacher_generation(setup,operations):
    class ArithmeticModel(Model):
        async def complete(self,messages,schema):
            assert schema is DurationProposal, 'Arithmetic setup must not ask another model to recreate the plan'
            self.calls.append((messages,schema))
            return proposal(kind='arithmetic',goal='完成20道10以内口算',domain='数学',topic='口算',
                totalUnits=20,maxNumber=10,operations=operations)
    service,current=setup;model=ArithmeticModel()
    body=request(current,'20道10以内'+('加减法' if operations=='add-subtract' else '乘除法'),task=False,source='')
    result=run(service,model,body)
    assert result.plan.kind=='arithmetic' and result.plan.operations==operations
    assert result.plan.totalUnits==20 and result.plan.maxNumber==10
    assert result.plan.initialLow==result.durationForecast.low
    assert result.plan.initialHigh==result.durationForecast.high
    assert '先摸底' in result.reply and '直接开始' in result.reply
    assert len(model.calls)==1
    assert run(service,model,body).plan==result.plan  # Exact retry reuses saved result.
    assert len(model.calls)==1


def test_personal_history_is_sent_to_model_without_raw_answers(setup,store,monkeypatch):
    import backend.semantic_vectors as vectors
    monkeypatch.setattr(vectors,'embed',lambda texts:[[1.0] for _ in texts])
    service,current=setup;duration=DurationService(service)
    assert duration.retrieve(proposal(),current['id'],now())==[]
    sid=historical_session(store);sample=seed_record(service,sid)
    records=duration.retrieve(proposal(),current['id'],now())
    assert len(records)==1 and records[0]['id']==sample and records[0]['actualSeconds']==120
    model=Model();result=run(service,model,request(current,'我想学Python语法',task=False))
    assert result.durationForecast.sampleCount==1 and result.durationForecast.low==7
    assert result.durationForecast.algorithmVersion=='llm-hybrid-quality-v3'
    assert '不足5条' in result.durationForecast.uncertainty
    from backend.duration_contracts import DurationJudgment
    judgment=[messages for messages,schema in model.calls if schema is DurationJudgment][0]
    assert 'actualSeconds' in judgment[-1]['content'] and 'PRIVATE' not in json.dumps(model.calls,default=str)
    with service.engine.connect() as db:
        assert db.execute(sa.select(sa.func.count()).select_from(t.duration_forecasts).where(t.duration_forecasts.c.learner_id==service.learner)).scalar_one()==1


def test_real_embedding_retrieves_current_users_related_learning_history(setup,store):
    from backend.semantic_vectors import CACHE_DIR
    if not any(CACHE_DIR.rglob('*.onnx')):pytest.skip('本地中文向量模型尚未下载')
    service,current=setup;sid=historical_session(store)
    related=seed_record(service,sid)
    with service.engine.begin() as db:
        db.execute(t.learning_records.update().where(t.learning_records.c.id==related).values(goal='Python编程入门',topic='循环重复执行代码'))
    result=DurationService(service).retrieve(proposal(goal='学习如何让程序反复执行',topic='循环',domain='Python编程'),current['id'],now())
    assert [item['id'] for item in result]==[related]
    assert result[0]['actualSeconds']==120


def test_retrieval_excludes_invalid_and_foreign_records(setup,store,monkeypatch):
    import backend.semantic_vectors as vectors
    monkeypatch.setattr(vectors,'embed',lambda texts:[[1.0] for _ in texts])
    service,current=setup;sid=historical_session(store)
    seed_record(service,current['id']);seed_record(service,sid,eligible=False)
    assert DurationService(service).retrieve(proposal(),current['id'],now())==[]
    with pytest.raises(HTTPException):DurationService(AgentStore(service.engine,'other-user')).retrieve(proposal(),current['id'],now())
    model=Model();body=request(current,'重新制定学习计划');body.context['learnerId']='other-user'
    with pytest.raises(HTTPException) as error:run(service,model,body)
    assert error.value.status_code==403 and model.calls==[]


def test_arithmetic_history_preserves_actual_time_and_specification(setup,store,monkeypatch):
    import backend.semantic_vectors as vectors
    monkeypatch.setattr(vectors,'embed',lambda texts:[[1.0] for _ in texts])
    service,current=setup;sid=historical_session(store)
    with service.engine.begin() as db:
        db.execute(t.completions.insert().values(id=uuid.uuid4().hex,learner_id=service.learner,task_id=sid,
            topic_id=None,local_id='timed-arithmetic',original_session_id=sid,kind='arithmetic',
            signature='arithmetic-v1:add-subtract:20:50:complete-and-correct',at_ms=now()-100,seconds=120,
            passed=True,disputed=False,time_valid=True,calibration_eligible=True,timing_basis='foreground-including-wait-v2',
            baseline_low=1,baseline_high=3,personal_low=1,personal_high=3,extra={'timedAttempts':50}))
    result=DurationService(service).retrieve(proposal(kind='arithmetic',goal='口算练习',domain='数学',topic='加减法',totalUnits=100,maxNumber=20,operations='add-subtract'),current['id'],now())
    assert len(result)==1 and result[0]['actualSeconds']==120 and ':50:' in result[0]['taskSpec']
    assert set(result[0]['retrieval']['routes'])=={'bm25','vector'}


@pytest.mark.parametrize('change',[
    {'eligible':False}, {'timing_valid':False}, {'completed':False}, {'disputed':True},
    {'created_ms':now()+1000000}, {'effective_duration':0}, {'specification':{'scope':'topic'}},
    {'conversation_id':'current'},
])
def test_history_bm25_recovers_vector_miss_but_never_bypasses_eligibility(setup,store,monkeypatch,change):
    import backend.semantic_vectors as vectors
    query='useEffect React callbacks'
    monkeypatch.setattr(vectors,'embed',lambda texts:[[1.,0.] if text==query else [0.,1.] for text in texts])
    service,current=setup;sid=historical_session(store);sample=seed_record(service,sid)
    with service.engine.begin() as db:
        db.execute(t.learning_records.update().where(t.learning_records.c.id==sample).values(goal='useEffect',topic='dependency array'))
    duration=DurationService(service);task=proposal(goal='useEffect',domain='React',topic='callbacks')
    records=duration.retrieve(task,current['id'],now())
    assert len(records)==1 and records[0]['id']==sample and records[0]['actualSeconds']==120
    assert set(records[0]['retrieval']['routes'])=={'bm25'} and records[0]['similarity'] is None
    assert records[0]['retrieval']['score']==records[0]['retrieval']['fusionScore']==pytest.approx(0.55/61)
    assert 'PRIVATE' not in json.dumps(records,ensure_ascii=False)
    if change.get('conversation_id')=='current':change=change|{'conversation_id':current['id']}
    with service.engine.begin() as db:
        db.execute(t.learning_records.update().where(t.learning_records.c.id==sample).values(**change))
    assert duration.retrieve(task,current['id'],now())==[]


def test_arithmetic_bm25_recovers_history_and_limits_result_to_five(setup,store,monkeypatch):
    import backend.semantic_vectors as vectors
    query='口算练习 数学 加减法'
    monkeypatch.setattr(vectors,'embed',lambda texts:[[1.,0.] if text==query else [0.,1.] for text in texts])
    service,current=setup;sid=historical_session(store);entries=[]
    for i in range(9):
        entries.append(dict(id=uuid.uuid4().hex,learner_id=service.learner,task_id=sid,topic_id=None,
            local_id=f'hybrid-arithmetic-{i}',original_session_id=sid,kind='arithmetic',
            signature='arithmetic-v1:add-subtract:20:50:complete-and-correct',at_ms=now()-1000,
            seconds=120+i,passed=True,disputed=False,time_valid=True,calibration_eligible=i<8,
            timing_basis='foreground-including-wait-v2',baseline_low=1,baseline_high=3,personal_low=1,personal_high=3,
            extra={'title':'口算练习'}))
    with service.engine.begin() as db:db.execute(t.completions.insert(),entries)
    task=proposal(kind='arithmetic',goal='口算练习',domain='数学',topic='加减法',
                  totalUnits=100,maxNumber=20,operations='add-subtract')
    records=DurationService(service).retrieve(task,current['id'],now())
    assert len(records)==5 and len({item['id'] for item in records})==5
    assert {item['id'] for item in records}<={row['local_id'] for row in entries[:8]}
    for rank,item in enumerate(records,1):
        assert set(item['retrieval']['routes'])=={'bm25'} and item['similarity'] is None
        assert item['retrieval']['score']==pytest.approx(0.55/(60+rank))
        assert item['actualSeconds']==next(row['seconds'] for row in entries if row['local_id']==item['id'])


def test_structured_records_distinguish_elapsed_effective_and_missing_time(setup,store):
    from backend.test_learning_workflow import FlowModel
    service,_=setup;current=clean_current(store);model=FlowModel();plan=None
    def turn(text,check=None,elapsed=0,effective=0,initial=False):
        nonlocal plan
        body=request(current,text,check,task=not initial)
        if plan:body.context['task']=plan.model_dump()
        body.context['timing']={'usedSeconds':elapsed,'study':{'basis':'foreground-including-wait-v2','effectiveSeconds':effective,
            'waitingSeconds':min(effective,20),'hiddenSeconds':elapsed-effective,'unclassifiedSeconds':0,'uncertain':False}}
        result=asyncio.run(LearningAgents(model,service,model.teach,ChatReply,PlanReply).run(body))
        if result.plan:plan=result.plan
        return result
    first=turn('我想学Python语法',initial=True)
    model.mode='fail';failed=turn('比较',first.check.model_dump(),60,30)
    model.mode='pass';next_step=turn('比较',failed.check.model_dump(),120,70)
    final=turn('比较',next_step.check.model_dump(),180,110)
    assert final.learningFlow.phase=='completed'
    confirm_final_clock(store,180,110,20)
    with service.engine.connect() as db:
        records=list(db.execute(sa.select(t.learning_records).where(t.learning_records.c.learner_id==service.learner).order_by(t.learning_records.c.created_ms)).mappings())
    assert len(records)==3
    qualified=[row for row in records if row['eligible']]
    assert len(qualified)==1 and qualified[0]['effective_duration']==110 and qualified[0]['elapsed_duration']==180
    assert qualified[0]['effective_seconds']==110 and qualified[0]['elapsed_seconds']==180
    assert qualified[0]['answer']=='' and qualified[0]['difficulty']=='introductory'
    assert qualified[0]['specification']['remedial'] is True
    with service.engine.connect() as db:
        assert db.execute(sa.select(t.agent_checks.c.answer).where(t.agent_checks.c.id==qualified[0]['check_id'])).scalar_one()=='比较'
    # Missing measurements are retained as NULL rather than wall-clock guesses.
    assert records[0]['assessment']['status']=='needs-review'
    # Disputing an earlier lesson invalidates the whole-task sample, including a final-row topic with another ID.
    remote=store.read();book=remote['notebook'];book['current']['profile']['evidence'][0]['disputed']=True
    save(store,book,remote['revision'])
    with service.engine.connect() as db:
        assert not db.execute(sa.select(t.learning_records.c.id).where(t.learning_records.c.learner_id==service.learner,t.learning_records.c.eligible==True)).first()


def test_missing_timing_is_null_and_never_becomes_a_personal_speed_sample(setup):
    from backend.test_learning_workflow import FlowModel,run as flow_run
    service,current=setup;model=FlowModel();first=flow_run(service,current,model)
    next_step=flow_run(service,current,model,'比较',first.check.model_dump())
    final=flow_run(service,current,model,'比较',next_step.check.model_dump())
    assert final.learningFlow.phase=='completed'
    with service.engine.connect() as db:
        records=list(db.execute(sa.select(t.learning_records).where(t.learning_records.c.learner_id==service.learner)).mappings())
    assert records and all(row['elapsed_seconds'] is None and row['effective_seconds'] is None and row['effective_duration'] is None and not row['eligible'] for row in records)


@pytest.mark.parametrize('metadata',[
    {'difficulty':'advanced'}, {'foundation':'experienced'}, {'assisted':True}, {'scopeChanged':True}])
def test_history_quality_filters_before_both_retrieval_routes(setup,store,monkeypatch,metadata):
    import backend.semantic_vectors as vectors
    monkeypatch.setattr(vectors,'embed',lambda texts:[[1.] for _ in texts])
    service,current=setup;sid=historical_session(store);identity=seed_record(service,sid)
    duration=DurationService(service)
    assert len(duration.retrieve(proposal(),current['id'],now()))==1
    with service.engine.begin() as db:
        db.execute(t.learning_records.update().where(t.learning_records.c.id==identity).values(
            specification=proposal().model_dump()|{'scope':'task'}|metadata))
    assert duration.retrieve(proposal(),current['id'],now())==[]


def test_legacy_eligible_row_with_prior_hint_is_excluded(setup,store,monkeypatch):
    import backend.semantic_vectors as vectors
    monkeypatch.setattr(vectors,'embed',lambda texts:[[1.] for _ in texts])
    service,current=setup;sid=historical_session(store);seed_record(service,sid)
    with service.engine.begin() as db:
        db.execute(t.agent_checks.update().where(t.agent_checks.c.conversation_id==sid).values(hinted=True))
    assert DurationService(service).retrieve(proposal(),current['id'],now())==[]


@pytest.mark.parametrize('hint',['给个提示','我参考了答案'])
def test_earlier_assistance_survives_restart_and_disqualifies_final_sample(setup,hint):
    from backend.test_learning_workflow import FlowModel
    service,current=setup;model=FlowModel();elapsed=0;plan=None
    def turn(text,check=None,initial=False):
        nonlocal elapsed,plan
        body=request(current,text,check,task=not initial)
        if plan:body.context['task']=plan.model_dump()
        body.context['timing']={'usedSeconds':elapsed,'study':{'basis':'foreground-including-wait-v2',
            'effectiveSeconds':elapsed,'waitingSeconds':0,'hiddenSeconds':0,'unclassifiedSeconds':0}}
        elapsed+=10
        result=asyncio.run(LearningAgents(model,service,model.teach,ChatReply,PlanReply).run(body))
        if result.plan:plan=result.plan
        return result
    first=turn('我想学Python',initial=True)
    helped=turn(hint,first.check.model_dump())
    assert helped.learningFlow.assisted
    service=AgentStore(service.engine,service.learner)
    prompted=turn('比较',helped.check.model_dump())
    passed=turn('比较',prompted.check.model_dump())
    final=turn('比较',passed.check.model_dump())
    assert final.learningFlow.phase=='completed'
    with service.engine.connect() as db:
        records=list(db.execute(sa.select(t.learning_records).where(
            t.learning_records.c.learner_id==service.learner)).mappings())
    assert records and all(not row['eligible'] for row in records)
    assert all(row['specification']['assisted'] for row in records)


def test_pause_restart_resume_accumulates_valid_segments_without_break_time(setup,store):
    from backend.test_learning_workflow import FlowModel
    service,_=setup;current=clean_current(store);model=FlowModel();plan=None
    def turn(text,elapsed,check=None,initial=False):
        nonlocal plan
        body=request(current,text,check,task=not initial)
        if plan:body.context['task']=plan.model_dump()
        body.context['timing']={'usedSeconds':elapsed,'study':{'basis':'foreground-including-wait-v2',
            'effectiveSeconds':elapsed,'waitingSeconds':0,'hiddenSeconds':0,'unclassifiedSeconds':0}}
        result=asyncio.run(LearningAgents(model,service,model.teach,ChatReply,PlanReply).run(body))
        if result.plan:plan=result.plan
        return result
    first=turn('我想学Python',0,initial=True)
    paused=turn('暂停',20,first.check.model_dump())
    assert paused.learningFlow.phase=='paused'
    service=AgentStore(service.engine,service.learner)
    resumed=turn('继续',20,first.check.model_dump())
    second=turn('比较',40,resumed.check.model_dump())
    final=turn('比较',60,second.check.model_dump())
    assert final.learningFlow.phase=='completed'
    confirm_final_clock(store,60,60)
    with service.engine.connect() as db:
        row=db.execute(sa.select(t.learning_records).where(t.learning_records.c.learner_id==service.learner,
            t.learning_records.c.eligible==True)).mappings().one()
    assert row['effective_duration']==60


@pytest.mark.parametrize('change',[{'goal':'Java并发'}, {'kind':'arithmetic'}, {'totalUnits':100}])
def test_task_change_requires_new_session_and_preserves_checkpoint(setup,change):
    service,current=setup;model=Model()
    first=run(service,model,request(current,'我想学Python',task=False))
    with service.engine.connect() as db:
        before=db.execute(sa.select(t.learning_flows.c.state).where(
            t.learning_flows.c.conversation_id==current['id'])).scalar_one()
    body=request(current,'继续',first.check.model_dump())
    body.context['task']=first.plan.model_dump()|change
    count=len(model.calls)
    with pytest.raises(HTTPException) as error:run(service,model,body)
    assert error.value.status_code==409 and '新建学习任务' in error.value.detail
    assert len(model.calls)==count
    with service.engine.connect() as db:
        after=db.execute(sa.select(t.learning_flows.c.state).where(
            t.learning_flows.c.conversation_id==current['id'])).scalar_one()
    assert before==after


def test_explicit_target_change_is_rejected_before_grading(setup):
    from backend.test_learning_workflow import FlowModel,run as flow_run
    service,current=setup;model=FlowModel();first=flow_run(service,current,model)
    with pytest.raises(HTTPException) as error:
        flow_run(service,current,model,'我要改学Java',first.check.model_dump())
    assert error.value.status_code==409


def test_final_sample_waits_for_browser_clock_and_includes_final_foreground_wait(setup,store):
    from backend.test_learning_workflow import FlowModel
    service,_=setup;current=clean_current(store);model=FlowModel();plan=None
    def turn(text,elapsed,effective,check=None):
        nonlocal plan
        body=request(current,text,check,task=bool(plan))
        if plan:body.context['task']=plan.model_dump()
        body.context['timing']={'usedSeconds':elapsed,'study':{'basis':'foreground-including-wait-v2',
            'effectiveSeconds':effective,'hiddenSeconds':elapsed-effective,'waitingSeconds':min(effective,10),
            'unclassifiedSeconds':0}}
        result=asyncio.run(LearningAgents(model,service,model.teach,ChatReply,PlanReply).run(body))
        if result.plan:plan=result.plan
        return result
    first=turn('我想学Python',0,0)
    second=turn('比较',30,25,first.check.model_dump())
    final=turn('比较',70,50,second.check.model_dump())
    assert final.learningFlow.phase=='completed'
    def final_row():
        with service.engine.connect() as db:
            return next(row for row in db.execute(sa.select(t.learning_records).where(
                t.learning_records.c.learner_id==service.learner)).mappings()
                if row['specification']['scope']=='task')
    assert not final_row()['eligible']
    # Final request spent 15 seconds waiting in foreground and 15 in background.
    confirm_final_clock(store,100,65,25)
    confirmed=final_row()
    assert confirmed['eligible'] and confirmed['effective_duration']==65
    assert confirmed['elapsed_duration']==100 and confirmed['specification']['timingFinalized']
    confirm_final_clock(store,100,65,25)
    assert final_row()==confirmed


@pytest.mark.parametrize('basis',['foreground-nonwaiting-v1','arithmetic-answer-v1'])
def test_old_timing_basis_is_never_mixed_into_new_forecasts(setup,store,monkeypatch,basis):
    import backend.semantic_vectors as vectors
    monkeypatch.setattr(vectors,'embed',lambda texts:[[1.] for _ in texts])
    service,current=setup;sid=historical_session(store);identity=seed_record(service,sid)
    with service.engine.begin() as db:
        db.execute(t.learning_records.update().where(t.learning_records.c.id==identity).values(timing_basis=basis))
    assert DurationService(service).retrieve(proposal(),current['id'],now())==[]


@pytest.mark.parametrize('changes',[
    {'basis':'foreground-nonwaiting-v1'}, {'waitingSeconds':101},
    {'unclassifiedSeconds':1}, {'uncertain':True}, {'hiddenSeconds':2},
])
def test_foreground_waiting_is_a_subset_and_invalid_snapshots_are_rejected(changes):
    from types import SimpleNamespace
    from backend.learning_records import timing_snapshot
    study={'basis':'foreground-including-wait-v2','effectiveSeconds':100,'waitingSeconds':40,
        'hiddenSeconds':0,'unclassifiedSeconds':0}
    assert timing_snapshot(SimpleNamespace(context={'timing':{'usedSeconds':100,'study':study}}))['valid']
    assert not timing_snapshot(SimpleNamespace(context={'timing':{'usedSeconds':100,'study':study|changes}}))['valid']
