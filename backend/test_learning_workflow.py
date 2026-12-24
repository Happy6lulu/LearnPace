import asyncio
import copy
import uuid
import pytest
import sqlalchemy as sa
from fastapi import HTTPException

from backend.app import ChatReply,PlanReply
from backend.agent_contracts import Evaluation
from backend.duration_contracts import DurationProposal
from backend.agent_store import AgentStore
from backend.learning_agents import LearningAgents
from backend.test_learning_agents import setup,request,Model
from backend.test_mysql import engine,store,save
from backend.db import schema as t
from backend.workflow_store import WorkflowStore


class FlowModel(Model):
    def __init__(self):
        super().__init__()
        self.mode='pass';self.teacher_calls=[];self.teacher_fail=False;self.bad_rubric=False
        self.gap_quote='变量不明白';self.gap_name='变量';self.criteria_count=1;self.met_limit=8;self.answer_quote='比较'

    async def complete(self,messages,schema):
        import json
        self.calls.append((messages,schema))
        inputs=json.loads(messages[-1]['content']) if messages else {}
        if schema is DurationProposal:return DurationProposal(goal='Python',domain='Python',topic='入门',difficulty='introductory',foundation='beginner',initialLow=30,initialHigh=60,reason='缺少个人历史依据')
        if schema is PlanReply:
            repair=(inputs.get('learningFlow') or {}).get('phase')=='replanning'
            return PlanReply(reply='安排前置补学。' if repair else '安排学习。',curriculum={
                'goal':'补学变量' if repair else 'Python',
                'steps':[{'title':'变量','goal':'认识变量','criteria':['解释变量']}]
                    if repair else [{'title':'条件','goal':'理解比较','prerequisites':['变量'],'criteria':['解释比较'] if self.criteria_count==1 else ['比较要点'+str(i) for i in range(self.criteria_count)]},
                                    {'title':'循环','goal':'理解循环','criteria':['解释循环']}]})
        if schema is Evaluation:
            met=self.mode=='pass'
            gap={'prerequisite':self.gap_name,'quote':self.gap_quote,'reason':'答案明确表示变量基础缺失'} if self.mode=='gap' else None
            return Evaluation(items=[{'index':i,'met':met and i<self.met_limit,'quote':self.answer_quote if met and i<self.met_limit else '',
                'reason':'有独立原话依据' if met and i<self.met_limit else '尚未解释比较含义'} for i,_ in enumerate(inputs['criteria'])],
                criticalError=False,feedback='已逐项核对',prerequisiteGap=gap)
        raise AssertionError(schema)

    async def teach(self,prepared):
        self.teacher_calls.append(prepared)
        if self.teacher_fail:raise HTTPException(502,'模拟教学失败')
        step=prepared.context['learningFlow']['step']
        return ChatReply(reply='针对性讲解：'+step['title'],asksCheck=True,checkDraft={
            'question':'请独立说明'+step['title'],'criteria':['错误的标准'] if self.bad_rubric else step['criteria'],
            'sourceQuote':'测试原文'})


def run(service,current,model,text='重新制定学习计划',pending=None,request_id=None):
    body=request(current,text,pending,request_id)
    return asyncio.run(LearningAgents(model,service,model.teach,ChatReply,PlanReply).run(body))


def test_plan_teach_fail_remediate_reassess_advance_and_finish(setup):
    service,current=setup;model=FlowModel()
    first=run(service,current,model)
    assert first.agentRole=='teacher' and first.learningFlow.phase=='awaiting-answer'
    assert first.check.topicId==first.learningFlow.steps[0].id
    assert len(model.teacher_calls)==1 and len(model.calls)==2
    model.mode='fail'
    failed=run(service,current,model,'比较',first.check.model_dump())
    assert failed.assessment.status=='needs-review'
    assert failed.learningFlow.current==0 and failed.check.id!=first.check.id
    assert model.teacher_calls[-1].context['learningFlow']['feedback']['unmet']
    assert failed.learningFlow.steps[0].status=='active'
    model.mode='pass'
    passed=run(service,current,model,'比较',failed.check.model_dump())
    assert passed.learningFlow.current==1 and passed.learningFlow.steps[0].status=='passed'
    assert passed.check.topicId==passed.learningFlow.steps[1].id
    final=run(service,current,model,'比较',passed.check.model_dump())
    assert final.learningFlow.phase=='completed' and final.check is None
    assert final.reply.count('本次独立检查通过')==1
    assert all(step.status=='passed' for step in final.learningFlow.steps)
    assert len(model.teacher_calls)==3  # Never creates a synthetic user answer or autonomous assessment.


def test_prerequisite_gap_replans_teaches_then_returns_to_original_course(setup):
    service,current=setup;model=FlowModel();first=run(service,current,model)
    original=first.learningFlow.steps[0].id
    model.mode='gap'
    gap=run(service,current,model,'变量不明白',first.check.model_dump())
    # A hint request remains teaching; a later explicit answer can substantiate a prerequisite gap.
    assert gap.assessment is None
    model.gap_quote='变量是什么我尚未学过'
    gap=run(service,current,model,model.gap_quote,gap.check.model_dump())
    assert gap.learningFlow.returnTo and gap.learningFlow.replans==1
    assert gap.learningFlow.steps[0].title=='变量'
    assert gap.assessment.prerequisiteGap.prerequisite=='变量'
    assert model.teacher_calls[-1].context['learningFlow']['isPrerequisiteCourse']
    # A fresh store and agent instance reconstruct their state from MySQL.
    service=AgentStore(service.engine,service.learner)
    model.mode='pass'
    back=run(service,current,model,'比较',gap.check.model_dump())
    assert back.learningFlow.returnTo is None and back.learningFlow.steps[0].id==original
    assert back.learningFlow.current==0 and back.check.topicId==original
    assert back.learningFlow.steps[0].status=='active'


@pytest.mark.parametrize('name,quote',[('不存在的前置知识','比较'),('变量','伪造答案原话')])
def test_unsubstantiated_gap_cannot_trigger_replanning(setup,name,quote):
    service,current=setup;model=FlowModel();first=run(service,current,model)
    model.mode='gap';model.gap_name=name;model.gap_quote=quote
    result=run(service,current,model,'比较',first.check.model_dump())
    assert result.assessment.prerequisiteGap is None
    assert result.learningFlow.replans==0 and result.learningFlow.returnTo is None
    assert len([schema for _,schema in model.calls if schema is PlanReply])==1


def test_pause_refresh_resume_preserves_unanswered_question_and_does_not_grade(setup,store):
    service,current=setup;model=FlowModel();first=run(service,current,model)
    paused=run(service,current,model,'累了，下次学',first.check.model_dump())
    assert paused.learningFlow.phase=='paused' and paused.control=='pause'
    assert paused.learningFlow.pendingCheck.id==first.check.id
    restored=store.read()['notebook']['current']
    assert restored['learningFlow']['phase']=='paused' and restored['pendingCheck']['id']==first.check.id
    before=len(model.calls),len(model.teacher_calls)
    resumed=run(service,current,model,'继续上次的内容',first.check.model_dump())
    assert resumed.check.id==first.check.id and resumed.learningFlow.phase=='awaiting-answer'
    assert (len(model.calls),len(model.teacher_calls))==before
    graded=run(service,current,model,'比较',resumed.check.model_dump())
    assert graded.assessment.status=='passed' and graded.learningFlow.current==1


def test_hints_require_fresh_independent_check_and_skip_is_not_passed(setup):
    service,current=setup;model=FlowModel();first=run(service,current,model)
    hinted=run(service,current,model,'给个提示',first.check.model_dump())
    assert hinted.check.id==first.check.id and hinted.check.hinted
    prompted=run(service,current,model,'比较',hinted.check.model_dump())
    assert prompted.assessment.status=='prompted' and prompted.learningFlow.current==0
    assert prompted.check.id!=hinted.check.id and not prompted.check.hinted
    skipped=run(service,current,model,'跳过',prompted.check.model_dump())
    assert skipped.learningFlow.current==1 and skipped.learningFlow.steps[0].status=='skipped'
    final=run(service,current,model,'比较',skipped.check.model_dump())
    assert final.learningFlow.phase=='completed' and '仍待验证' in final.reply


def test_failure_after_grading_retries_teaching_without_regrading(setup):
    service,current=setup;model=FlowModel();first=run(service,current,model)
    identity=uuid.uuid4().hex;model.teacher_fail=True
    with pytest.raises(HTTPException):run(service,current,model,'比较',first.check.model_dump(),identity)
    count=len([schema for _,schema in model.calls if schema is Evaluation])
    with service.engine.connect() as db:
        state=db.execute(sa.select(t.learning_flows.c.state).where(t.learning_flows.c.conversation_id==current['id'])).scalar_one()
    assert state['current']==1 and state['phase']=='teaching'
    model.teacher_fail=False
    result=run(service,current,model,'比较',first.check.model_dump(),identity)
    assert result.learningFlow.current==1 and result.check
    assert len([schema for _,schema in model.calls if schema is Evaluation])==count
    assert result.assessment.checkId==first.check.id
    again=run(service,current,model,'比较',first.check.model_dump(),identity)
    assert again.model_dump()==result.model_dump()


def test_workflow_lease_ownership_and_client_archive_cannot_replace_checkpoint(setup,store):
    service,current=setup;model=FlowModel();first=run(service,current,model)
    checkpoints=WorkflowStore(service)
    checkpoints.acquire(current['id'],'owner')
    with pytest.raises(HTTPException) as error:checkpoints.acquire(current['id'],'other')
    assert error.value.status_code==409
    checkpoints.release(current['id'],'other')
    with pytest.raises(HTTPException):checkpoints.acquire(current['id'],'third')
    checkpoints.release(current['id'],'owner')
    foreign=WorkflowStore(AgentStore(service.engine,'other-learner'))
    with pytest.raises(HTTPException):foreign.acquire(current['id'],'foreign')
    remote=store.read();book=remote['notebook'];book['current']['learningFlow']['phase']='completed'
    save(store,book,remote['revision'])
    assert store.read()['notebook']['current']['learningFlow']['phase']=='awaiting-answer'


def test_mismatched_rubric_stops_before_saving_question_and_can_resume(setup):
    service,current=setup;model=FlowModel();model.bad_rubric=True
    with pytest.raises(HTTPException,match='评分标准'):run(service,current,model)
    with service.engine.connect() as db:
        assert db.execute(sa.select(sa.func.count()).select_from(t.agent_checks).where(t.agent_checks.c.conversation_id==current['id'])).scalar_one()==0
    model.bad_rubric=False
    result=run(service,current,model,'继续')
    assert result.learningFlow.phase=='awaiting-answer' and result.check


def test_step_requires_all_criteria_not_only_eighty_percent(setup):
    service,current=setup;model=FlowModel();model.criteria_count=5;model.met_limit=4
    first=run(service,current,model)
    partial=run(service,current,model,'比较',first.check.model_dump())
    assert partial.assessment.coverage==.8 and partial.assessment.status=='needs-review'
    assert partial.learningFlow.current==0 and partial.learningFlow.steps[0].status=='active'


def test_long_source_selection_does_not_change_saved_question_fingerprint(setup):
    service,current=setup;model=FlowModel()
    current=copy.deepcopy(current);current['source']=('比较与循环的测试原文。\n'*1500)
    first=run(service,current,model)
    result=run(service,current,model,'比较',first.check.model_dump())
    assert result.assessment.status=='passed' and result.learningFlow.current==1
    changed=copy.deepcopy(current);changed['source']+='另一本资料'
    with pytest.raises(HTTPException,match='资料或仓库已改变'):
        run(service,changed,model,'比较',result.check.model_dump())


def test_lost_response_replays_new_question_without_regrading_previous_answer(setup):
    service,current=setup;model=FlowModel();first=run(service,current,model)
    # Simulate failure after the durable final checkpoint but before parent result commit.
    original=service.finish;flag={'failed':False}
    def fail_parent(identity,token,result,trace,error=None):
        if result and result.get('learningFlow') and not flag['failed']:
            flag['failed']=True
            raise HTTPException(502,'模拟响应落盘前失败')
        return original(identity,token,result,trace,error)
    service.finish=fail_parent
    identity=uuid.uuid4().hex
    with pytest.raises(HTTPException):run(service,current,model,'比较',first.check.model_dump(),identity)
    count=len(model.calls),len(model.teacher_calls)
    result=run(service,current,model,'比较',first.check.model_dump(),identity)
    assert result.learningFlow.current==1 and result.check.id!=first.check.id
    assert (len(model.calls),len(model.teacher_calls))==count
    assert result.assessment.checkId==first.check.id


def test_full_latest_answer_survives_context_budgets_and_cancellation_resumes_checkpoint(setup):
    service,current=setup;model=FlowModel();first=run(service,current,model)
    model.answer_quote='末尾独立依据'
    text='陈述'*3500+model.answer_quote
    async def interrupted():
        started=asyncio.Event()
        async def blocked(_):started.set();await asyncio.Event().wait()
        agents=LearningAgents(model,service,blocked,ChatReply,PlanReply)
        task=asyncio.create_task(agents.run(request(current,text,first.check.model_dump())))
        await asyncio.wait_for(started.wait(),5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    asyncio.run(interrupted())
    evaluated=[messages for messages,schema in model.calls if schema is Evaluation]
    assert len(evaluated)==1 and model.answer_quote in evaluated[0][-1]['content']
    result=run(service,current,model,text,first.check.model_dump())
    assert result.assessment.coverage==1 and result.learningFlow.current==1
    assert len([schema for _,schema in model.calls if schema is Evaluation])==1


def test_http_sse_runs_planning_teaching_and_failed_assessment_handoff(setup,monkeypatch):
    import json,httpx
    from pydantic import SecretStr
    from fastapi.testclient import TestClient
    from backend.app import create_app,Settings
    from backend.test_streaming import wire
    from backend.test_app import model_response
    service,current=setup;calls=[]
    monkeypatch.setattr('backend.app.agent_store_for',lambda _:service)
    def handler(request):
        body=json.loads(request.content);prompt=body['messages'][0]['content'];calls.append(prompt)
        if '耗时预测子Agent' in prompt:
            return model_response(DurationProposal(goal='条件',domain='Python',topic='条件',initialLow=2,initialHigh=6,reason='缺少个人历史依据').model_dump())
        if '课程规划子Agent' in prompt:
            output={'reply':'安排计划','curriculum':{'goal':'条件','steps':[{'title':'条件','goal':'理解比较','criteria':['解释比较']}]}}
        elif '独立评估子Agent' in prompt:
            assert not body.get('stream') and 'tools' not in body
            return model_response({'items':[{'index':0,'met':False,'quote':'','reason':'尚未解释比较'}],
                'criticalError':False,'feedback':'针对比较补学'})
        else:
            context=json.JSONDecoder().raw_decode(prompt.split('当前上下文：')[1])[0]
            assert context['learningFlow']['step']['criteria']==['解释比较']
            output={'reply':'讲解比较','checkDraft':{'question':'请独立解释比较','criteria':['解释比较'],'sourceQuote':'测试原文'}}
        assert body.get('stream')
        return httpx.Response(200,text=wire([json.dumps(output,ensure_ascii=False)]))
    def final(response):
        frames=[frame for frame in response.text.split('\n\n') if frame.startswith('event: done')]
        assert len(frames)==1, response.text
        data=json.loads(frames[0].split('data: ')[1]);assert 'checkDraft' not in data
        assert set(data['check'])=={'id','topicId','question','hinted'}
        return data
    with TestClient(create_app(Settings(SecretStr('fake')),httpx.MockTransport(handler))) as client:
        first=final(client.post('/api/chat/stream',json=request(current,'重新制定学习计划').model_dump()))
        assert first['learningFlow']['phase']=='awaiting-answer'
        second=final(client.post('/api/chat/stream',json=request(current,'比较',first['check']).model_dump()))
        assert second['assessment']['status']=='needs-review' and second['agentRole']=='teacher'
        assert second['check']['id']!=first['check']['id']
    assert len(calls)==5


def test_mcp_progress_reads_authoritative_checkpoint_before_browser_save(setup):
    from backend.mcp_server import LearningReader
    service,current=setup;model=FlowModel();first=run(service,current,model)
    reader=LearningReader(service.engine,service.learner)
    progress=reader.progress(current['id'])
    assert progress['learningFlow']['phase']=='awaiting-answer'
    assert progress['topics'][0]['local_id']==first.learningFlow.steps[0].id
    result=run(service,current,model,'比较',first.check.model_dump())
    progress=reader.progress(current['id'])
    assert progress['learningFlow']['current']==1 and progress['topics'][0]['status']=='verified'
    assert progress['topics'][1]['local_id']==result.check.topicId


def test_existing_learning_task_starts_the_loop_without_requiring_a_new_dialog(setup,store):
    service,current=setup;model=FlowModel()
    remote=store.read();book=remote['notebook']
    book['current']['task']={'title':'条件判断','goal':'解释比较','kind':'learning','initialLow':2,'initialHigh':6}
    save(store,book,remote['revision'])
    result=run(service,current,model,'继续解释比较')
    assert result.learningFlow.phase=='awaiting-answer' and result.check
    assert any(schema is PlanReply for _,schema in model.calls)


def test_teacher_retries_mismatched_rubric_without_overwriting_it(setup):
    service,current=setup;model=FlowModel();original=model.teach;calls=[]
    async def teach(prepared):
        calls.append(prepared)
        result=await original(prepared)
        if len(calls)==1:result.checkDraft.criteria=['不匹配']
        return result
    model.teach=teach
    result=run(service,current,model)
    assert len(calls)==2 and '逐字逐项复制' in calls[1].messages[-1].content
    assert result.check and result.learningFlow.phase=='awaiting-answer'
    with service.engine.connect() as db:
        row=db.execute(sa.select(t.agent_checks).where(t.agent_checks.c.id==result.check.id)).mappings().one()
    assert row['criteria']==['解释比较']


def test_resume_recovers_saved_answer_after_evaluation_worker_crash(setup):
    service,current=setup;model=FlowModel();first=run(service,current,model)
    with service.engine.connect() as db:
        row=db.execute(sa.select(t.agent_checks).where(t.agent_checks.c.id==first.check.id)).mappings().one()
    service.claim_check(first.check.id,current['id'],row['topic_id'],row['source_hash'],'比较')
    with service.engine.begin() as db:
        db.execute(t.agent_checks.update().where(t.agent_checks.c.id==first.check.id).values(lease_until_ms=0))
    result=run(service,current,model,'继续',first.check.model_dump())
    assert result.assessment.status=='passed' and result.learningFlow.current==1
    assert result.recoveredAnswer=='比较'
    calls=[messages for messages,schema in model.calls if schema is Evaluation]
    assert len(calls)==1 and '比较' in calls[0][-1]['content']
    with service.engine.connect() as db:
        row=db.execute(sa.select(t.agent_checks).where(t.agent_checks.c.id==first.check.id)).mappings().one()
    assert row['answer']=='比较' and row['status']=='completed'


def test_resume_reuses_completed_assessment_after_checkpoint_failure(setup,monkeypatch):
    service,current=setup;model=FlowModel();first=run(service,current,model)
    original=WorkflowStore.save;failed=False
    def interrupt(store,sid,token,flow):
        nonlocal failed
        if flow.lastAssessment and not failed:
            failed=True
            raise HTTPException(503,'模拟评估后服务中断')
        return original(store,sid,token,flow)
    monkeypatch.setattr(WorkflowStore,'save',interrupt)
    with pytest.raises(HTTPException):run(service,current,model,'比较',first.check.model_dump())
    count=len([schema for _,schema in model.calls if schema is Evaluation])
    resumed=run(service,current,model,'继续',first.check.model_dump())
    assert resumed.assessment.checkId==first.check.id and resumed.learningFlow.current==1
    assert resumed.recoveredAnswer=='比较'
    assert len([schema for _,schema in model.calls if schema is Evaluation])==count
    with service.engine.connect() as db:
        assert db.execute(sa.select(sa.func.count()).select_from(t.learning_records).where(t.learning_records.c.check_id==first.check.id)).scalar_one()==1


def test_resume_does_not_steal_an_active_evaluation_lease(setup):
    service,current=setup;model=FlowModel();first=run(service,current,model)
    with service.engine.connect() as db:
        row=db.execute(sa.select(t.agent_checks).where(t.agent_checks.c.id==first.check.id)).mappings().one()
    _,token,_=service.claim_check(first.check.id,current['id'],row['topic_id'],row['source_hash'],'比较')
    with pytest.raises(HTTPException,match='正在评估'):run(service,current,model,'继续',first.check.model_dump())
    with service.engine.connect() as db:
        row=db.execute(sa.select(t.agent_checks).where(t.agent_checks.c.id==first.check.id)).mappings().one()
    assert row['lease_token']==token and row['answer']=='比较'
