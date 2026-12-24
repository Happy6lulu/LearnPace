import asyncio,json
import httpx,pytest
from backend.test_mysql import engine,store
from scripts.deepseek_eval_runner import Budget,BudgetStop,run_campaign

def test_no_authorization_no_http():
    with pytest.raises(PermissionError):asyncio.run(run_campaign())

def test_budget_stops_before_request():
    b=Budget(max_calls=1,max_cost=1)
    b.reserve({'a':'x'})
    with pytest.raises(BudgetStop):b.reserve({'a':'x'})
    with pytest.raises(BudgetStop):Budget(max_cost=.000001).reserve({'a':'x'})

def test_mock_runner_uses_production_assessor_and_persists_trace(engine,tmp_path):
    seen=[]
    def handler(req):
        data=json.loads(req.content);seen.append(data)
        assert data['temperature']==0 and data['model']=='deepseek-v4-pro'
        payload=json.loads(data['messages'][-1]['content'])
        assert payload['hinted'] is True
        assert not {'candidate_expected_status','category','reference_answer'} & payload.keys()
        out={'items':[{'index':i,'met':True,'quote':payload['answer'],'reason':'mock'} for i in range(len(payload['criteria']))],'criticalError':False,'feedback':'mock'}
        return httpx.Response(200,json={'model':'deepseek-v4-pro','usage':{'prompt_tokens':100,'completion_tokens':50,'total_tokens':150},'choices':[{'finish_reason':'stop','message':{'content':json.dumps(out,ensure_ascii=False)}}]})
    result=asyncio.run(run_campaign(transport=httpx.MockTransport(handler),case_ids=['V2-NEW-09'],output_dir=tmp_path/'run'))
    assert result['status']=='completed',result
    case=result['cases'][0]
    assert case['final']['status']=='prompted' and case['audit']['attempts'][0]['hinted']
    from backend.trace_store import TraceStore
    trace=TraceStore(engine,case['learner']).read(case['trace_id'])
    assert any(s['name']=='model.http' for s in trace['spans'])
    assert len(seen)==1 and result['calls']==1

def test_format_retry_and_database_isolation(engine,tmp_path):
    calls=[]
    def handler(req):
        data=json.loads(req.content);calls.append(data)
        usage={'prompt_tokens':100,'completion_tokens':30,'total_tokens':130}
        if len(calls)==1:return httpx.Response(200,json={'model':'deepseek-v4-pro','usage':usage,'choices':[{'finish_reason':'stop','message':{'content':'invalid-json'}}]})
        payload=json.loads(data['messages'][-2]['content'])
        out={'items':[{'index':i,'met':True,'quote':payload['answer'],'reason':'mock'} for i in range(len(payload['criteria']))],'criticalError':False,'feedback':'mock'}
        return httpx.Response(200,json={'model':'deepseek-v4-pro','usage':usage,'choices':[{'finish_reason':'stop','message':{'content':json.dumps(out,ensure_ascii=False)}}]})
    result=asyncio.run(run_campaign(transport=httpx.MockTransport(handler),case_ids=['V2-JUC-01'],output_dir=tmp_path/'retry'))
    assert result['status']=='completed' and result['calls']==2
    case=result['cases'][0]
    assert len(case['audit']['attempts'])==1 and case['audit']['firstCommittedTransition']
    from backend.agent_store import AgentStore
    from fastapi import HTTPException
    with pytest.raises(HTTPException):AgentStore(engine,'unrelated-user').evaluation_audit(case['session_id'],case['check_id'])

def test_failed_usage_or_budget_stops_further_calls(engine,tmp_path):
    seen=[]
    def handler(req):
        seen.append(req)
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'invalid'}}]})
    result=asyncio.run(run_campaign(transport=httpx.MockTransport(handler),case_ids=['V2-JUC-01','V2-JUC-02'],output_dir=tmp_path/'stopped'))
    assert result['status']=='UNKNOWN' and result['usage_uncertain'] and result['calls']==1
    assert len(seen)==1 and len(result['cases'])==1

def test_eight_case_smoke_mock(engine,tmp_path):
    def handler(req):
        data=json.loads(req.content);payload=json.loads(data['messages'][-1]['content'])
        assert 'candidate_expected_status' not in payload and payload['reference']==''
        out={'items':[{'index':i,'met':True,'quote':payload['answer'],'reason':'mock'} for i in range(len(payload['criteria']))],'criticalError':False,'feedback':'mock'}
        return httpx.Response(200,json={'model':'deepseek-v4-pro','usage':{'prompt_tokens':100,'completion_tokens':50,'total_tokens':150},'choices':[{'finish_reason':'stop','message':{'content':json.dumps(out,ensure_ascii=False)}}]})
    result=asyncio.run(run_campaign(transport=httpx.MockTransport(handler),output_dir=tmp_path/'eight'))
    assert result['status']=='completed' and len(result['cases'])==8 and result['calls']==8
    assert all(c['audit']['attempts'][0]['rawJudgment'] and c['audit']['firstCommittedTransition'] for c in result['cases'])
    assert result['formal_metrics'] is None

def test_campaign_budget_stops_before_http(engine,tmp_path):
    seen=[]
    def handler(req):seen.append(req);raise AssertionError('must not reach HTTP')
    result=asyncio.run(run_campaign(transport=httpx.MockTransport(handler),case_ids=['V2-JUC-01'],max_cost=.000001,output_dir=tmp_path/'budget'))
    assert result['status']=='stopped' and result['calls']==0
    assert result['cases'][0]['status']=='budget_stopped' and seen==[]

def test_formal_whitelist_is_frozen_and_limits_remain(monkeypatch,tmp_path):
    import scripts.deepseek_eval_runner as runner
    import json
    ids=runner.allowed_case_ids()
    assert len(ids)==30 and 'V2-JUC-05' in ids and 'V2-NEW-30' not in ids
    assert runner.MAX_CASES==8 and runner.MAX_CALLS==16
    changed=tmp_path/'changed.json'
    data=json.loads(runner.FORMAL_SELECTION.read_text(encoding='utf-8'))
    data['candidate_ids'][0]='V2-NEW-30'
    changed.write_text(json.dumps(data),encoding='utf-8')
    monkeypatch.setattr(runner,'FORMAL_SELECTION',changed)
    with pytest.raises(ValueError,match='case list changed'):runner.allowed_case_ids()

def test_non_smoke_confirmed_case_uses_same_agent_path(engine,tmp_path):
    def handler(req):
        data=json.loads(req.content);payload=json.loads(data['messages'][-1]['content'])
        assert data['model']=='deepseek-v4-pro' and data['temperature']==0
        assert not {'candidate_expected_status','reference_answer','category'} & payload.keys()
        out={'items':[{'index':i,'met':True,'quote':payload['answer'],'reason':'mock'} for i in range(len(payload['criteria']))],'criticalError':False,'feedback':'mock'}
        return httpx.Response(200,json={'model':'deepseek-v4-pro','usage':{'prompt_tokens':100,'completion_tokens':50,'total_tokens':150},'choices':[{'finish_reason':'stop','message':{'content':json.dumps(out,ensure_ascii=False)}}]})
    result=asyncio.run(run_campaign(transport=httpx.MockTransport(handler),case_ids=['V2-JUC-05'],output_dir=tmp_path/'formal'))
    assert result['status']=='completed' and result['calls']==1
    assert result['cases'][0]['audit']['attempts'][0]['validatedAssessment']['status']=='passed'

def test_outside_formal_whitelist_cannot_execute():
    with pytest.raises(ValueError,match='Invalid case'):
        asyncio.run(run_campaign(transport=httpx.MockTransport(lambda _:None),case_ids=['V2-NEW-30']))

def test_formal_batch_size_cannot_exceed_eight():
    import scripts.deepseek_eval_runner as runner
    ids=list(runner.allowed_case_ids())[:9]
    with pytest.raises(ValueError,match='Invalid case'):
        asyncio.run(run_campaign(transport=httpx.MockTransport(lambda _:None),case_ids=ids))

def test_cli_forwards_selected_cases_without_changing_limits(monkeypatch,capsys):
    import sys
    import scripts.deepseek_eval_runner as runner
    seen={}
    async def fake(**kwargs):
        seen.update(kwargs)
        return {'run_id':'a'*32,'status':'completed','calls':0,'estimated_cost_usd':0}
    monkeypatch.setattr(runner,'run_campaign',fake)
    monkeypatch.setattr(sys,'argv',['runner','--case-id','V2-JUC-05','--case-id','V2-JUC-07'])
    runner.main()
    assert seen['case_ids']==['V2-JUC-05','V2-JUC-07']
    assert seen['max_calls']==16 and seen['max_cost']==1.0 and not seen['authorized']
