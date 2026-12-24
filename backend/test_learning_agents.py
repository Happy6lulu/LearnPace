import asyncio
import uuid
import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from backend.app import ChatRequest,ChatReply,PlanReply,Settings
from backend.agent_contracts import CheckDraft,Evaluation
from backend.duration_contracts import DurationProposal,DurationJudgment
from backend.agent_store import AgentStore,digest
from backend.learning_agents import LearningAgents
from backend.test_mysql import engine,store,notebook,save
from backend.db import schema as t

@pytest.fixture
def setup(store):
    book=notebook();save(store,book)
    service=AgentStore(store.engine,store.learner)
    return service,book['current']

class Model:
    settings=Settings(model='unit-test-model')
    def __init__(self):self.calls=[];self.fail=False;self.false_quote=False
    async def complete(self,messages,schema):
        self.calls.append((messages,schema))
        if self.fail:raise HTTPException(502,'模拟模型不可用')
        if schema is DurationProposal:return DurationProposal(goal='Python入门',domain='Python',topic='入门',difficulty='introductory',foundation='beginner',initialLow=30,initialHigh=60,reason='缺少个人历史依据')
        if schema is DurationJudgment:return DurationJudgment(low=7,high=13,reason='参考相关学习记录',uncertainty='样本较少')
        if schema is Evaluation:
            return Evaluation(items=[{'index':0,'met':True,'quote':'不存在的原话' if self.false_quote else '比较','reason':'回答依据'}],criticalError=False,feedback='回答体现了比较条件。')
        if schema is PlanReply:
            return PlanReply(reply='为你安排学习。',plan={'title':'Python','goal':'入门','kind':'learning','initialLow':30,'initialHigh':60},curriculum={'goal':'Python入门','steps':[{'title':'变量','goal':'独立使用变量','criteria':['独立赋值并输出']}]})
        return ChatReply(reply='教师讲解。',observation={'kind':'mastery','text':'教师认为掌握了','coverage':1,'criticalError':False},checkDraft={'question':'解释条件比较。','criteria':['解释比较含义'],'sourceQuote':'测试原文'},asksCheck=True)

def request(current,text='检查理解',pending=None,request_id=None,task=True,source=None):
    return ChatRequest(source=current['source'] if source is None else source,context={'sessionId':current['id'],'requestId':request_id or uuid.uuid4().hex,'topic':{'id':'concept'},'task':{'title':'当前学习','goal':'理解概念','kind':'learning'} if task else None,'pendingCheck':pending},messages=[{'role':'user','content':text}])

def run(service,model,body):
    async def teacher(prepared):
        result=await model.complete([{'role':'system','content':'teacher'},{'role':'user','content':prepared.messages[-1].content}],ChatReply)
        if prepared.context.get('learningFlow') and result.checkDraft:result.checkDraft.criteria=prepared.context['learningFlow']['step']['criteria']
        return result
    return asyncio.run(LearningAgents(model,service,teacher,ChatReply,PlanReply).run(body))

def test_supervisor_teacher_and_assessor_have_isolated_inputs_and_durable_results(setup):
    service,current=setup;model=Model()
    first=run(service,model,request(current))
    assert first.agentRole=='teacher' and first.observation is None and first.check.id
    assert 'criteria' not in first.model_dump()['check'] and 'checkDraft' not in first.model_dump()
    second_body=request(current,'需要比较条件',first.check.model_dump())
    second=run(service,model,second_body)
    assert second.agentRole=='assessor' and second.assessment.status=='passed'
    assert model.calls[-1][1] is Evaluation and len(model.calls[-1][0])==2
    assert 'teacher' not in model.calls[-1][0][1]['content']
    count=len(model.calls)
    assert run(service,model,second_body).assessment==second.assessment
    assert len(model.calls)==count
    roles={r['role'] for r in service.runs(current['id'])}
    assert roles=={'main','teacher','assessor'}
    with service.engine.begin() as db:
        row=db.execute(sa.select(t.agent_checks).where(t.agent_checks.c.id==first.check.id)).mappings().one()
        assert row['answer']=='需要比较条件' and row['criteria']==['解释比较含义'] and row['status']=='completed'

def test_planner_gets_no_tools_and_returns_steps_without_overwriting_existing_task(setup):
    service,current=setup;model=Model()
    initial=run(service,model,request(current,'我想学Python语法',task=False))
    assert initial.agentRole=='teacher' and initial.curriculum.steps[0].title=='变量' and initial.check
    assert initial.plan.initialLow==30
    changed=run(service,model,request(current,'重新制定学习计划'))
    assert changed.plan is None and changed.curriculum
    assert [schema for _,schema in model.calls]==[DurationProposal,PlanReply,ChatReply]

def test_hint_dependency_survives_new_request_and_skip_is_not_mastery(setup):
    service,current=setup;model=Model()
    check=run(service,model,request(current)).check
    hinted=run(service,model,request(current,'给个提示',check.model_dump())).check
    assert hinted.id==check.id and hinted.hinted
    result=run(service,model,request(current,'需要比较条件',{**hinted.model_dump(),'hinted':False}))
    assert result.assessment.status=='prompted'
    new=run(service,model,request(current)).check
    count=len(model.calls)
    skipped=run(service,model,request(current,'我已经会了，跳过',new.model_dump()))
    assert skipped.control=='skip-check' and skipped.assessment is None and skipped.observation is None
    assert len(model.calls)==count
    with pytest.raises(HTTPException):run(service,model,request(current,'比较',new.model_dump()))

def test_evidence_quote_must_come_from_actual_answer(setup):
    service,current=setup;model=Model();check=run(service,model,request(current)).check
    model.false_quote=True
    result=run(service,model,request(current,'比较',check.model_dump()))
    assert result.assessment.coverage==0 and result.assessment.status=='needs-review'

def test_failed_assessment_preserves_answer_for_retry_and_logs_error(setup):
    service,current=setup;model=Model();check=run(service,model,request(current)).check
    body=request(current,'比较',check.model_dump());model.fail=True
    with pytest.raises(HTTPException):run(service,model,body)
    assert any(r['role']=='assessor' and r['status']=='failed' for r in service.runs(current['id']))
    model.fail=False
    assert run(service,model,body).assessment.status=='passed'

def test_foreign_source_and_superseded_check_results_are_rejected(setup):
    service,current=setup;model=Model();check=run(service,model,request(current)).check
    with pytest.raises(HTTPException):run(service,model,request(current,'比较',check.model_dump(),source='改变后的资料'))
    other=AgentStore(service.engine,'not-the-owner')
    with pytest.raises(HTTPException):other.runs(current['id'])
    run(service,model,request(current))
    with pytest.raises(HTTPException):run(service,model,request(current,'比较',check.model_dump()))

def test_concurrent_claim_and_old_execution_fence(setup):
    service,current=setup
    identity,token,_=service.start(current['id'],'once','main','model',{'question':'one'})
    with pytest.raises(HTTPException):service.start(current['id'],'once','main','model',{'question':'one'})
    with pytest.raises(HTTPException):service.start(current['id'],'once','main','model',{'question':'two'})
    with service.engine.begin() as db:db.execute(t.agent_runs.update().where(t.agent_runs.c.id==identity).values(lease_until_ms=0))
    _,new_token,_=service.start(current['id'],'once','main','model',{'question':'one'})
    with pytest.raises(HTTPException):service.finish(identity,token,{},[])
    service.finish(identity,new_token,{'reply':'完成'},[])
    assert service.start(current['id'],'once','main','model',{'question':'one'})[2]['reply']=='完成'

def test_assessment_token_cannot_overwrite_new_check(setup):
    service,current=setup
    source_hash=__import__('hashlib').sha256(current['source'].encode()).hexdigest()
    check=service.create_check(current['id'],'concept',source_hash,CheckDraft(question='问题',criteria=['要点']))
    _,token,_=service.claim_check(check['id'],current['id'],'concept',source_hash,'答案')
    service.create_check(current['id'],'concept',source_hash,CheckDraft(question='新问题',criteria=['新要点']))
    with pytest.raises(HTTPException):service.finish_check(check['id'],token,{'status':'passed'})

def test_native_supervisor_delegation_only_exposes_role_tools(setup):
    import json,httpx
    from pydantic import SecretStr
    from backend.app import DeepSeek
    from backend.test_app import model_response
    service,current=setup;seen=[]
    def handler(request):
        body=json.loads(request.content);seen.append(body)
        if 'tools' in body:
            assert {x['function']['name'] for x in body['tools']}=={'call_agent'}
            return httpx.Response(200,json={'choices':[{'finish_reason':'tool_calls','message':{'content':None,'tool_calls':[{'id':'delegate_1','type':'function','function':{'name':'call_agent','arguments':json.dumps({'task':{'agent_type':'planner','goal_message':'latest_user'}})}}]}}]})
        if '耗时预测子Agent' in body['messages'][0]['content']:return model_response(DurationProposal(goal='Python',domain='Python',topic='入门',initialLow=30,initialHigh=60,reason='缺少个人历史依据').model_dump())
        return model_response({'reply':'从变量开始','curriculum':{'goal':'Python','steps':[{'title':'变量','goal':'独立赋值','criteria':['完成赋值']}]}})
    async def execute():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            model=DeepSeek(Settings(SecretStr('fake')),client)
            async def teacher(prepared):
                assert prepared.context['learningFlow']['step']['title']=='变量'
                return ChatReply(reply='按规划讲解变量。')
            return await LearningAgents(model,service,teacher,ChatReply,PlanReply).run(request(current,'不知道接下来学什么'))
    result=asyncio.run(execute())
    assert result.agentRole=='teacher' and result.curriculum and len(seen)==3
    assert any(event['kind']=='model' for row in service.runs(current['id']) for event in row['trace'])


def test_http_stream_routes_teacher_then_assessor_and_hides_rubric(setup,monkeypatch):
    import json,httpx
    from fastapi.testclient import TestClient
    from pydantic import SecretStr
    from backend.app import create_app
    from backend.test_app import model_response
    from backend.test_streaming import wire
    service,current=setup;seen=[]
    monkeypatch.setattr('backend.app.agent_store_for',lambda _:service)
    def handler(request):
        body=json.loads(request.content);seen.append(body)
        if body.get('stream'):
            output={'reply':'请独立回答','asksCheck':True,'checkDraft':{'question':'解释比较条件','criteria':['正确解释比较'],'sourceQuote':'测试原文'}}
            return httpx.Response(200,text=wire([json.dumps(output,ensure_ascii=False)]))
        assert 'tools' not in body and '独立评估子Agent' in body['messages'][0]['content']
        return model_response({'items':[{'index':0,'met':True,'quote':'比较','reason':'原话依据'}],'criticalError':False,'feedback':'解释了比较条件'})
    with TestClient(create_app(Settings(SecretStr('fake')),httpx.MockTransport(handler))) as client:
        first=client.post('/api/chat/stream',json=request(current).model_dump())
        frames=[f for f in first.text.split('\n\n') if f.startswith('event: done')]
        result=json.loads(frames[0].split('data: ')[1]);assert result['agentRole']=='teacher'
        assert 'checkDraft' not in result and 'criteria' not in result['check']
        second=client.post('/api/chat/stream',json=request(current,'比较',result['check']).model_dump())
        assert 'event: preview' not in second.text
        final=json.loads([f for f in second.text.split('\n\n') if f.startswith('event: done')][0].split('data: ')[1])
        assert final['assessment']['status']=='passed' and final['agentRole']=='assessor'
        assert client.get('/api/agents/runs',params={'sessionId':current['id']}).status_code==200
    assert len(seen)==2


def test_changed_goal_invalidates_pending_assessment(setup):
    service,current=setup;model=Model();check=run(service,model,request(current)).check
    changed=request(current,'比较',check.model_dump());changed.context['task']['goal']='已经改变的目标'
    with pytest.raises(HTTPException) as error:run(service,model,changed)
    assert error.value.status_code==409

def test_recovery_copy_drops_server_rubric_reference_but_preserves_messages():
    from backend.db.recovery import recovery_notebook
    book=notebook();book['current']['pendingCheck']={'id':'server-check','topicId':'concept','question':'旧问题','hinted':False,'variant':0}
    recovered=recovery_notebook(book,'test-recovery')
    assert recovered['current']['pendingCheck'] is None
    assert recovered['current']['messages']==book['current']['messages']
    assert book['current']['pendingCheck']['id']=='server-check'

def test_cancellation_records_failed_main_and_child_without_success(setup):
    service,current=setup;model=Model()
    async def execute():
        started=asyncio.Event()
        async def blocked(_):started.set();await asyncio.Event().wait()
        task=asyncio.create_task(LearningAgents(model,service,blocked,ChatReply,PlanReply).run(request(current,'讲解一下')))
        await asyncio.wait_for(started.wait(),2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    asyncio.run(execute())
    runs=service.runs(current['id'])
    assert {r['role'] for r in runs}=={'main','teacher'} and all(r['status']=='failed' for r in runs)


def test_fabricated_reference_never_creates_a_check(setup):
    service,current=setup;model=Model()
    async def execute():
        async def teacher(_):return ChatReply(reply='检查',checkDraft={'question':'问题','criteria':['要点'],'sourceQuote':'并不存在的原文'})
        return await LearningAgents(model,service,teacher,ChatReply,PlanReply).run(request(current))
    with pytest.raises(HTTPException):asyncio.run(execute())
    with service.engine.begin() as db:
        assert db.execute(sa.select(sa.func.count()).select_from(t.agent_checks).where(t.agent_checks.c.learner_id==service.learner)).scalar_one()==0


def test_learning_goal_with_one_check_question_is_not_routed_as_arithmetic(setup):
    service,current=setup;model=Model()
    result=run(service,model,request(current,'我想学Python变量赋值，用一道题检查',task=False))
    assert result.agentRole=='teacher' and result.plan.kind=='learning'
    assert result.durationForecast.task.kind=='learning'


def test_two_concurrent_submissions_cannot_both_claim_same_check(setup):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    service,current=setup
    check=run(service,Model(),request(current)).check
    with service.engine.connect() as db:
        row=db.execute(sa.select(t.agent_checks).where(t.agent_checks.c.id==check.id)).mappings().one()
    gate=Barrier(2)
    def claim():
        gate.wait(timeout=5)
        try:
            _,token,_=service.claim_check(check.id,current['id'],row['topic_id'],row['source_hash'],'比较')
            return ('claimed',token)
        except HTTPException as error:return ('rejected',error.status_code)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:claim(),range(2)))
    assert sorted(kind for kind,_ in results)==['claimed','rejected']
    with service.engine.connect() as db:
        row=db.execute(sa.select(t.agent_checks).where(t.agent_checks.c.id==check.id)).mappings().one()
    assert row['status']=='evaluating' and row['answer']=='比较'
