import asyncio
import json
import httpx
import pytest
from pydantic import SecretStr
from fastapi.testclient import TestClient
from backend.app import Settings,create_app,ChatRequest
from backend.agent_context import commander_input,teacher_input,planner_input,assessor_input
from backend.teaching_graph import compact_body
from backend.agent_execution import parallel_reads
from backend.test_learning_agents import setup,request
from backend.test_mysql import engine,store
from backend.test_app import model_response,client_for
from backend.test_github import tool_response


def test_environment_selects_strong_commander_and_assessor_with_light_workers(monkeypatch):
    for name in ('DEEPSEEK_API_KEY','DEEPSEEK_MODEL','DEEPSEEK_MAIN_MODEL','DEEPSEEK_PLANNER_MODEL','DEEPSEEK_TEACHER_MODEL','DEEPSEEK_ASSESSOR_MODEL'):monkeypatch.delenv(name,raising=False)
    monkeypatch.setattr('backend.app.dotenv_values',lambda _: {'DEEPSEEK_API_KEY':'private','DEEPSEEK_MODEL':'light','DEEPSEEK_ASSESSOR_MODEL':'reviewer'})
    settings=Settings.from_environment()
    assert settings.for_role('main').model=='deepseek-v4-pro'
    assert settings.for_role('teacher').model==settings.for_role('planner').model=='light'
    assert settings.for_role('assessor').model=='reviewer'
    assert settings.for_role('main').api_key.get_secret_value()=='private'


def test_worker_contexts_have_allowlists_and_independent_message_budgets():
    body=ChatRequest(source='资料'*100,messages=[{'role':'assistant' if i%2==0 else 'user','content':'x'*5000} for i in range(12)],context={'sessionId':'private-session','requestId':'private-request','topic':{'id':'private-topic','title':'条件判断'},'task':{'title':'Python','goal':'独立作答','private':'secret'},'profile':{'evidence':[{'id':'private-evidence','topicId':'private-topic','kind':'foundation','strength':'self-report','text':'零基础'}]},'pendingCheck':{'id':'private-check','question':'比较条件？','hinted':True},'timing':{'usedSeconds':10,'private':'secret','study':{'effectiveSeconds':3,'waitingSeconds':7,'hidden':True}},'practice':{'completed':2,'answers':'secret'}})
    compact=compact_body(body)
    teacher=teacher_input(compact)
    assert len(teacher.messages)<=8 and sum(len(m.content) for m in teacher.messages)<=12000
    encoded=json.dumps(teacher.context)
    assert all(value not in encoded for value in ('private-session','private-request','private-evidence','private-check','private-topic','secret'))
    assert teacher.context['pendingCheck']=={'question':'比较条件？','hinted':True}
    planner=planner_input(compact)
    assert 'messages' not in planner and 'pendingCheck' not in planner and 'practice' not in planner
    commander=commander_input(compact,True)
    assert set(commander)=={'question','task','topic','hasSavedCheck','savedCheckId'}
    assessor=assessor_input({'question':'题','criteria':['标准'],'source_quote':'原文','hinted':True,'teacherVerdict':'已经掌握'},'真实答案')
    assert set(assessor)=={'question','criteria','reference','basis','hinted','answer'}
    assert '已经掌握' not in json.dumps(assessor,ensure_ascii=False)


def test_role_models_are_used_by_http_requests_and_persisted_logs(setup,monkeypatch):
    service,current=setup;seen=[]
    monkeypatch.setattr('backend.app.agent_store_for',lambda _:service)
    def handler(request):
        body=json.loads(request.content);seen.append(body)
        if 'tools' in body:
            assert body['model']=='commander'
            return tool_response('call_agent',{'task':{'agent_type':'planner','goal_message':'latest_user'}},'delegate_1')
        prompt=body['messages'][0]['content']
        if '耗时预测子Agent' in prompt:
            assert body['model']=='shared'
            return model_response({'goal':'条件','domain':'Python','topic':'条件','initialLow':2,'initialHigh':6,'reason':'缺少个人历史依据'})
        if '课程规划子Agent' in prompt:
            assert body['model']=='planner-light'
            return model_response({'reply':'安排学习','curriculum':{'goal':'条件判断','steps':[{'title':'条件判断','goal':'独立解释','criteria':['解释比较']}]}})
        if '独立评估子Agent' in prompt:
            assert body['model']=='assessor-strong' and 'tools' not in body
            return model_response({'items':[{'index':0,'met':True,'quote':'比较','reason':'原话依据'}],'criticalError':False,'feedback':'说明比较'})
        assert body['model']=='teacher-light'
        context_text=prompt.split('当前上下文：')[1]
        assert 'requestId' not in context_text and 'sourceHash' not in context_text
        return model_response({'reply':'请回答','checkDraft':{'question':'比较？','criteria':['解释比较'],'sourceQuote':'测试原文'}})
    settings=Settings(SecretStr('fake'),model='shared',main_model='commander',planner_model='planner-light',teacher_model='teacher-light',assessor_model='assessor-strong')
    with TestClient(create_app(settings,httpx.MockTransport(handler))) as client:
        planned=client.post('/api/chat',json=request(current,'不知道接下来学什么').model_dump())
        assert planned.status_code==200 and planned.json()['agentRole']=='teacher'
        first=client.post('/api/chat',json=request(current).model_dump());assert first.status_code==200
        second=client.post('/api/chat',json=request(current,'比较',first.json()['check']).model_dump())
        assert second.status_code==200 and second.json()['assessment']['status']=='passed'
    expected={'main':'commander','teacher':'teacher-light','planner':'planner-light','assessor':'assessor-strong','forecaster':'shared'}
    assert all(row['model']==expected[row['role']] for row in service.runs(current['id']))
    assert [body['model'] for body in seen]==['commander','shared','planner-light','teacher-light','assessor-strong']


def test_parallel_read_limit_and_output_order():
    async def run():
        active=0;maximum=0;gate=asyncio.Event()
        async def execute(value):
            nonlocal active,maximum
            active+=1;maximum=max(maximum,active)
            if active==2:gate.set()
            await asyncio.wait_for(gate.wait(),1)
            await asyncio.sleep(0)
            active-=1
            return value*2
        assert await parallel_reads([1,2,3,4],execute)==[2,4,6,8]
        assert maximum==2 and active==0
    asyncio.run(run())


def test_failed_parallel_read_cancels_other_pending_reads():
    async def run():
        started=asyncio.Event();closed=asyncio.Event()
        async def execute(value):
            if value==1:
                await started.wait();raise RuntimeError('fail')
            started.set()
            try:await asyncio.Event().wait()
            finally:closed.set()
        with pytest.raises(RuntimeError):await parallel_reads([1,2],execute)
        assert closed.is_set()
    asyncio.run(run())


def test_native_batch_executes_independent_reads_concurrently_with_paired_results():
    async def handler(request):
        if request.url.host=='api.github.com':
            state['active']+=1;state['max']=max(state['max'],state['active'])
            if state['active']==2:gate.set()
            await asyncio.wait_for(gate.wait(),1)
            await asyncio.sleep(0);state['active']-=1
            return httpx.Response(200,json={'items':[]})
        body=json.loads(request.content)
        if 'tools' not in body:return model_response({'reply':'搜索结束'})
        outputs=[m for m in body['messages'] if m['role']=='tool']
        if outputs:
            assert [m['tool_call_id'] for m in outputs]==['first','second']
            return tool_response()
        return httpx.Response(200,json={'choices':[{'finish_reason':'tool_calls','message':{'content':None,'tool_calls':[{'id':identity,'type':'function','function':{'name':'github_search','arguments':json.dumps({'query':identity})}} for identity in ('first','second')]}}]})
    state={'active':0,'max':0};gate=asyncio.Event()
    with client_for(handler) as client:
        response=client.post('/api/chat',json={'messages':[{'role':'user','content':'搜索 GitHub 教程'}]})
        assert response.status_code==200
    assert state['max']==2


def test_classified_timing_roundtrips_in_mysql_without_rewriting_legacy_totals(store):
    from backend.test_mysql import notebook,save
    book=notebook();current=book['current']
    current['studyTiming']={'basis':'foreground-nonwaiting-v1','effectiveSeconds':10,'waitingSeconds':15,'hiddenSeconds':5,'unclassifiedSeconds':0,'waiting':False,'hidden':False}
    save(store,book)
    restored=store.read()['notebook']['current']
    assert restored['seconds']==30
    assert restored['studyTiming']==current['studyTiming']
