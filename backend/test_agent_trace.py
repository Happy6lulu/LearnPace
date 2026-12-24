"""Trace integration uses real MySQL/Chroma and controlled provider envelopes.

No learner timings or provider token counts are synthesized as production metrics.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import time

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr
import sqlalchemy as sa

from backend.app import create_app, Settings
from backend.agent_store import AgentStore
from backend.agent_trace import (RequestTrace, current_trace, current_span, span,
                                 record, trace_sink, token_usage)
from backend.trace_store import TraceStore
from backend.db import schema as t
from backend.test_mysql import engine, store
from backend.test_learning_agents import setup, request as learning_request


def request(*args, **kwargs):
    # Focused HTTP tests have no uploaded source; full RAG test opts in explicitly.
    kwargs.setdefault("source", "")
    return learning_request(*args, **kwargs)
from backend.test_duration_service import historical_session, seed_record
from backend.test_streaming import wire


SECRET = 'NEVER_LOG_AUTH_KEY'


def envelope(output, usage=True):
    data = {'choices': [{'finish_reason': 'stop', 'message': {
        'content': json.dumps(output, ensure_ascii=False), 'reasoning_content': 'NEVER_LOG_THOUGHT'}}]}
    if usage:
        data['usage'] = {'prompt_tokens': 101, 'completion_tokens': 17, 'total_tokens': 118}
    return httpx.Response(200, json=data)


def app_for(service, monkeypatch, handler):
    monkeypatch.setattr('backend.app.agent_store_for', lambda _: service)
    return create_app(Settings(SecretStr(SECRET)), httpx.MockTransport(handler))


def assert_tree(data):
    spans = data['spans']
    ids = {s['spanId'] for s in spans}
    assert len(ids) == len(spans)
    roots = [s for s in spans if s['parentSpanId'] is None]
    assert len(roots) == 1 and roots[0]['name'] == 'http.request'
    for item in spans:
        assert item['parentSpanId'] is None or item['parentSpanId'] in ids
        assert item['endedAt'] >= item['startedAt']
        assert item['durationMs'] >= 0 and item['status'] != 'running'
    def flatten(nodes):
        return [s['spanId'] for s in nodes] + [identity for s in nodes for identity in flatten(s['children'])]
    assert set(flatten(data['tree'])) == ids


def test_full_supervisor_forecast_plan_teach_and_history_are_linked(setup, store, monkeypatch):
    service, current = setup
    sample = seed_record(service, historical_session(store), seconds=120)
    monkeypatch.setattr('backend.semantic_vectors.embed', lambda texts: [[1., 0.] for _ in texts])
    def handler(req):
        body = json.loads(req.content)
        system = body['messages'][0]['content']
        if system.startswith('判断资料是否足以'):
            return envelope({'enough': True, 'reason': 'fixture evidence', 'queries': []})
        if 'tools' in body:
            data = {'choices': [{'finish_reason': 'tool_calls', 'message': {'content': None,
                'tool_calls': [{'id': 'delegate_1', 'type': 'function', 'function': {'name': 'call_agent',
                    'arguments': json.dumps({'task': {'agent_type': 'planner', 'goal_message': 'latest_user'}})}}]}}],
                'usage': {'prompt_tokens': 30, 'completion_tokens': 10, 'total_tokens': 40}}
            return httpx.Response(200, json=data)
        if '耗时预测子Agent' in system:
            return envelope({'goal': 'Python入门', 'domain': 'Python', 'topic': '变量',
                'initialLow': 30, 'initialHigh': 60, 'reason': '缺少个人历史依据'})
        if '你是耗时预测Agent' in system:
            return envelope({'low': 3, 'high': 8, 'reason': '参考相似历史', 'uncertainty': '样本少'})
        if '课程规划子Agent' in system:
            return envelope({'reply': '先学习变量', 'curriculum': {'goal': 'Python入门',
                'steps': [{'title': '变量', 'goal': '独立赋值', 'criteria': ['独立赋值']}]}})
        return envelope({'reply': '学习变量', 'asksCheck': True, 'checkDraft': {
            'question': '给变量赋值', 'criteria': ['独立赋值'], 'sourceQuote': '测试原文'}})
    with TestClient(app_for(service, monkeypatch, handler)) as client:
        response = client.post('/api/chat', json=request(current, '帮我决定先学什么 PRIVATE_ANSWER', task=False, source=current['source']).model_dump(),
                               headers={'X-Trace-ID': 'untrusted-client-id'})
        assert response.status_code == 200, response.text
        trace_id = response.headers['x-trace-id']
        assert response.json()['traceId'] == trace_id and len(trace_id) == 32
        data = client.get('/api/agents/traces/' + trace_id).json()
        assert_tree(data)
        assert data['status'] == 'succeeded'
        names = {s['name'] for s in data['spans']}
        assert {'main.route','call_agent','retrieval.hybrid','model.http','save.forecast',
                'save.agent_run.finish','save.checkpoint'} <= names
        workers = [s for s in data['spans'] if s['name'] == 'call_agent']
        assert {s['agentRole'] for s in workers} == {'forecaster','planner','teacher'}
        model_calls = [s for s in data['spans'] if s['name'] == 'model.http']
        assert len(model_calls) == 6  # Includes the evidence sufficiency model call.
        assert {s['agentRole'] for s in model_calls} == {'main','forecaster','planner','teacher'}
        assert sum(s['attributes']['usage']['total_tokens'] for s in model_calls) == 40 + 118 * 5
        retrieval = next(s for s in data['spans'] if s['name'] == 'retrieval.hybrid' and s['attributes']['queryConditions']['scope']=='learning')
        assert retrieval['attributes']['adoptedRecordIds'] == [sample]
        assert retrieval['attributes']['fusionRanking'][0]['sourceRecordId'] == sample
        assert retrieval['attributes']['bm25Candidates'] and retrieval['attributes']['vectorCandidates']
        forecast = next(s for s in data['spans'] if s['name'] == 'duration.predict')
        assert forecast['attributes']['prediction']['sampleIds'] == [sample]
        assert data['forecasts'][0]['reason'] == '参考相似历史'
        assert data['forecasts'][0]['low'] == 3
        listing = client.get('/api/agents/traces', params={'sessionId': current['id']}).json()
        assert listing['items'][0]['id'] == trace_id
        # Original durable run logs link back to the new request trace.
        events = [event for run in service.runs(current['id']) for event in run['trace']]
        assert any(event.get('traceId') == trace_id for event in events)
        raw = json.dumps(data, ensure_ascii=False)
        assert all(secret not in raw for secret in [SECRET,'PRIVATE_ANSWER','NEVER_LOG_THOUGHT','PRIVATE 原始答案','测试原文'])
        monkeypatch.setattr('backend.app.agent_store_for', lambda _: AgentStore(service.engine,'foreign-user'))
        assert client.get('/api/agents/traces/' + trace_id).status_code == 404
        assert client.get('/api/agents/traces', params={'sessionId': current['id']}).status_code == 404


def test_provider_failure_has_status_reason_and_unknown_usage_without_body(setup, monkeypatch):
    service, current = setup
    with TestClient(app_for(service, monkeypatch, lambda _: httpx.Response(429,text='PRIVATE_UPSTREAM_BODY'))) as client:
        response = client.post('/api/chat',json=request(current,'讲解').model_dump())
        assert response.status_code == 502
        data = client.get('/api/agents/traces/' + response.headers['x-trace-id']).json()
        assert_tree(data)
        assert data['status'] == 'failed'
        model = next(s for s in data['spans'] if s['name'] == 'model.http')
        assert model['status'] == 'failed'
        assert model['attributes']['upstreamStatus'] == 429
        assert model['error']['reason'] == 'upstream_or_invalid_response'
        assert model['attributes']['usage'] == token_usage()
        assert 'PRIVATE_UPSTREAM_BODY' not in json.dumps(data) and SECRET not in json.dumps(data)


def test_stream_final_usage_frame_keeps_producer_context_and_done_trace(setup, monkeypatch):
    service,current=setup
    def handler(req):
        assert json.loads(req.content)['stream_options'] == {'include_usage': True}
        frames=wire(['{"reply":"讲解"}']).removesuffix('data: [DONE]\n\n')
        frames+='data: '+json.dumps({'choices':[],'usage':{'prompt_tokens':20,'completion_tokens':5,'total_tokens':25}})+'\n\n'
        return httpx.Response(200,text=frames+'data: [DONE]\n\n')
    with TestClient(app_for(service,monkeypatch,handler)) as client:
        response=client.post('/api/chat/stream',json=request(current,'讲解').model_dump())
        trace_id=response.headers['x-trace-id']
        final=json.loads([s for s in response.text.split('\n\n') if s.startswith('event: done')][0].split('data: ')[1])
        assert final['traceId']==trace_id
        data=client.get('/api/agents/traces/'+trace_id).json()
        assert_tree(data)
        call=next(s for s in data['spans'] if s['name']=='model.http')
        assert call['attributes']['usage']['total_tokens']==25 and call['agentRole']=='teacher'


def test_stream_error_is_failed_even_when_http_status_is_200(setup,monkeypatch):
    service,current=setup
    with TestClient(app_for(service,monkeypatch,lambda _:httpx.Response(500,text='PRIVATE'))) as client:
        response=client.post('/api/chat/stream',json=request(current,'讲解').model_dump())
        assert response.status_code==200 and 'event: error' in response.text
        data=client.get('/api/agents/traces/'+response.headers['x-trace-id']).json()
        assert data['status']=='failed'
        call=next(s for s in data['spans'] if s['name']=='model.http')
        assert call['attributes']['upstreamStatus']==500 and call['status']=='failed'


def test_concurrent_http_requests_never_mix_trace_role_or_usage(setup,store,monkeypatch):
    service,current=setup
    other={**current,'id':historical_session(store)}
    async def handler(req):
        text=json.loads(req.content)['messages'][-1]['content']
        count=11 if 'LEFT' in text else 22
        await asyncio.sleep(.03)
        response=envelope({'reply':'讲解'})
        body=response.json();body['usage']={'prompt_tokens':count,'completion_tokens':2,'total_tokens':count+2}
        return httpx.Response(200,json=body)
    with TestClient(app_for(service,monkeypatch,handler)) as client:
        bodies=[request(current,'讲解 LEFT_PRIVATE').model_dump(),request(other,'讲解 RIGHT_PRIVATE').model_dump()]
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses=list(pool.map(lambda body:client.post('/api/chat',json=body),bodies))
        assert all(r.status_code==200 for r in responses)
        ids=[r.headers['x-trace-id'] for r in responses]
        assert ids[0]!=ids[1]
        for identity,count in zip(ids,[11,22]):
            data=client.get('/api/agents/traces/'+identity).json();assert_tree(data)
            calls=[s for s in data['spans'] if s['name']=='model.http']
            assert len(calls)==1 and calls[0]['attributes']['usage']['prompt_tokens']==count
            assert 'LEFT_PRIVATE' not in json.dumps(data) and 'RIGHT_PRIVATE' not in json.dumps(data)


def test_trace_export_failure_does_not_change_success_or_model_error(setup,monkeypatch,caplog):
    service,current=setup
    def fail(*_):raise RuntimeError('PRIVATE_EXPORT_ERROR')
    monkeypatch.setattr(TraceStore,'save',fail)
    with TestClient(app_for(service,monkeypatch,lambda _:envelope({'reply':'讲解'}))) as client:
        response=client.post('/api/chat',json=request(current,'讲解').model_dump())
        assert response.status_code==200 and response.json()['traceId']==response.headers['x-trace-id']
    with TestClient(app_for(service,monkeypatch,lambda _:httpx.Response(500))) as client:
        assert client.post('/api/chat',json=request(current,'讲解').model_dump()).status_code==502
    assert 'Trace persistence unavailable' in caplog.text and 'PRIVATE_EXPORT_ERROR' not in caplog.text


def test_missing_usage_and_format_retry_are_not_estimated_or_double_counted(setup,monkeypatch):
    service,current=setup;calls=0
    def handler(_):
        nonlocal calls
        calls+=1
        if calls==1:
            return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'not-json'}}],
                'usage':{'prompt_tokens':8,'completion_tokens':1,'total_tokens':9}})
        return envelope({'reply':'讲解'},usage=False)
    with TestClient(app_for(service,monkeypatch,handler)) as client:
        response=client.post('/api/chat',json=request(current,'讲解').model_dump())
        assert response.status_code==200
        data=client.get('/api/agents/traces/'+response.headers['x-trace-id']).json()
        calls=[s for s in data['spans'] if s['name']=='model.http']
        assert len(calls)==2
        assert calls[0]['attributes']['usage']['total_tokens']==9
        assert calls[1]['attributes']['usage']['status']=='unknown'
        assert calls[1]['attributes']['usage']['total_tokens'] is None
        assert any(s['name']=='model.validate' and s['status']=='failed' for s in data['spans'])


def test_context_propagates_through_tasks_threads_and_cancellation():
    trace=RequestTrace();token=current_trace.set(trace)
    try:
        async def execute():
            with span('http.request'):
                started=asyncio.Event()
                async def child():
                    with span('child'):
                        def worker():
                            with span('thread'):
                                assert current_trace.get() is trace
                        await asyncio.to_thread(worker)
                        started.set()
                        await asyncio.Event().wait()
                task=asyncio.create_task(child())
                await started.wait();task.cancel()
                with pytest.raises(asyncio.CancelledError):await task
        asyncio.run(execute())
        rows={s['name']:s for s in trace.spans}
        assert rows['thread']['parentSpanId']==rows['child']['spanId']
        assert rows['child']['status']=='failed' and rows['child']['error']['reason']=='cancelled'
        assert current_span.get() is None
    finally:current_trace.reset(token)


def test_old_event_sink_failure_and_span_limits_are_best_effort():
    trace=RequestTrace();token=current_trace.set(trace)
    def fail(_):raise RuntimeError('secret')
    sink=trace_sink.set(fail)
    try:
        with span('root'):
            record('test')
            for _ in range(300):
                with span('step'):pass
        assert len(trace.spans)==256 and trace.dropped==45
    finally:
        trace_sink.reset(sink);current_trace.reset(token)


def test_usage_only_accepts_provider_nonnegative_integer_fields():
    assert token_usage({'prompt_tokens':False,'completion_tokens':-1,'total_tokens':'3'})==token_usage()
    value=token_usage({'prompt_tokens':10,'completion_tokens':2})
    assert value['prompt_tokens']==10 and value['total_tokens'] is None and value['status']=='unknown'


def test_idempotent_replay_has_new_trace_and_links_original_execution(setup,monkeypatch):
    service,current=setup;calls=0
    def handler(_):
        nonlocal calls
        calls+=1
        return envelope({'reply':'讲解'})
    with TestClient(app_for(service,monkeypatch,handler)) as client:
        body=request(current,'讲解').model_dump()
        first=client.post('/api/chat',json=body);second=client.post('/api/chat',json=body)
        assert first.status_code==second.status_code==200 and calls==1
        assert first.json()['traceId']!=second.json()['traceId']
        data=client.get('/api/agents/traces/'+second.json()['traceId']).json()
        reused=next(s for s in data['spans'] if s['name']=='save.agent_run.start')
        assert reused['attributes']['reusedTraceIds']==[first.json()['traceId']]
        assert not any(s['name']=='model.http' for s in data['spans'])


def test_network_timeout_records_cause_without_exception_string(setup,monkeypatch):
    service,current=setup
    def handler(_):raise httpx.ReadTimeout('PRIVATE_TIMEOUT_SECRET')
    with TestClient(app_for(service,monkeypatch,handler)) as client:
        response=client.post('/api/chat',json=request(current,'讲解').model_dump())
        assert response.status_code==504
        data=client.get('/api/agents/traces/'+response.headers['x-trace-id']).json()
        call=next(s for s in data['spans'] if s['name']=='model.http')
        assert call['error']['reason']=='timeout' and call['status']=='failed'
        assert 'PRIVATE_TIMEOUT_SECRET' not in json.dumps(data)


def test_partial_stream_usage_is_preserved_when_stream_is_incomplete(setup,monkeypatch):
    service,current=setup
    def handler(_):
        # A provider returned usage but never delivered [DONE]. It still must be recorded.
        frames=wire(['{"reply":"未完成"}'],done=False)
        frames+='data: '+json.dumps({'choices':[],'usage':{'prompt_tokens':9,'completion_tokens':2,'total_tokens':11}})+'\n\n'
        return httpx.Response(200,text=frames)
    with TestClient(app_for(service,monkeypatch,handler)) as client:
        response=client.post('/api/chat/stream',json=request(current,'讲解').model_dump())
        data=client.get('/api/agents/traces/'+response.headers['x-trace-id']).json()
        assert data['status']=='failed'
        call=next(s for s in data['spans'] if s['name']=='model.http')
        assert call['status']=='failed' and call['attributes']['usage']['total_tokens']==11


def test_slow_export_timeout_never_logs_late_driver_exception(setup,monkeypatch,caplog):
    service,current=setup
    def delayed(*_):
        time.sleep(1.1)
        raise RuntimeError('PRIVATE_LATE_DRIVER_ERROR')
    monkeypatch.setattr(TraceStore,'save',delayed)
    with TestClient(app_for(service,monkeypatch,lambda _:envelope({'reply':'讲解'}))) as client:
        response=client.post('/api/chat',json=request(current,'讲解').model_dump())
        assert response.status_code==200
        time.sleep(.2)  # Let the late failure reach the task callback while the app loop is alive.
        assert client.get('/api/health').status_code==200
    assert 'Trace persistence unavailable' in caplog.text
    assert 'PRIVATE_LATE_DRIVER_ERROR' not in caplog.text
    assert 'exception was never retrieved' not in caplog.text
