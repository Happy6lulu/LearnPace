"""Real MySQL reliability campaign. Run with scripts/run_reliability.py."""
import json, os, time, uuid
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from backend.test_mysql import engine, store
from backend.test_learning_agents import setup
from backend.test_learning_workflow import FlowModel, run
from backend.agent_contracts import Evaluation
from backend.workflow_store import WorkflowStore
from backend.db import schema as t
from backend.agent_trace import RequestTrace, current_trace, span
from backend.trace_store import TraceStore

@pytest.fixture
def evidence(setup, request):
    service, current = setup
    trace = RequestTrace(); trace.session_id = current['id']
    token = current_trace.set(trace)
    data = {'nodeid': request.node.nodeid, 'states': [], 'stale_attempts': 0, 'blocked': 0}
    def snapshot(label):
        with service.engine.connect() as db:
            state = {}
            for table in (t.learning_flows,t.agent_checks,t.agent_runs,t.learning_records):
                records = db.execute(sa.select(table).where(table.c.conversation_id==current['id'])).mappings().all()
                fields = ('id','status','state','lease_token','lease_until_ms','answer','result','check_id','role')
                state[table.name] = [{k:v for k,v in r.items() if k in fields} for r in records]
            data['states'].append({'label':label,'tables':state})
    data['snapshot'] = snapshot
    try:
        with span('campaign.case'):
            snapshot('initial')
            yield data
    finally:
        snapshot('final')
        TraceStore(service.engine, service.learner).save(trace)
        data.pop('snapshot'); data['trace'] = {'traceId':trace.id,'sessionId':trace.session_id,'spans':trace.spans}
        current_trace.reset(token)
        target = os.environ.get('RELIABILITY_RUN_DIR')
        if target:
            with (Path(target)/'evidence.jsonl').open('a',encoding='utf-8') as f: f.write(json.dumps(data,ensure_ascii=False,default=str)+'\n')

def count(service, table, sid):
    with service.engine.connect() as db:
        return db.execute(sa.select(sa.func.count()).select_from(table).where(table.c.conversation_id==sid)).scalar_one()

def expire(service, table, identity):
    with service.engine.begin() as db:
        db.execute(table.update().where(table.c.id==identity).values(lease_until_ms=0))

@pytest.mark.parametrize('iteration',range(20))
@pytest.mark.parametrize('scenario',list('ABCDE'))
def test_campaign(setup,evidence,monkeypatch,scenario,iteration):
    service,current=setup; sid=current['id']; model=FlowModel(); snap=evidence['snapshot']
    from backend.knowledge_research import EvidenceDecision
    original_complete=model.complete
    async def complete(messages,schema):
        if schema is EvidenceDecision:return EvidenceDecision(enough=True,reason='fixture evidence',queries=[])
        return await original_complete(messages,schema)
    model.complete=complete
    monkeypatch.setattr('backend.semantic_vectors.embed',lambda texts:[[1.,0.] for _ in texts])
    first=run(service,current,model); snap('planned')
    check=first.check
    with service.engine.connect() as db:
        row=db.execute(sa.select(t.agent_checks).where(t.agent_checks.c.id==check.id)).mappings().one()
    args=(check.id,sid,row['topic_id'],row['source_hash'],'比较')
    if scenario in 'AB':
        identity=uuid.uuid4().hex
        if scenario=='A': model.teacher_fail=True
        else:
            original=WorkflowStore.save; fired=False
            def interrupt(store,sid,token,flow):
                nonlocal fired
                if flow.lastAssessment and not fired:
                    fired=True
                    if iteration%2: original(store,sid,token,flow)
                    raise HTTPException(503,'checkpoint injection')
                return original(store,sid,token,flow)
            monkeypatch.setattr(WorkflowStore,'save',interrupt)
        with pytest.raises(HTTPException): run(service,current,model,'比较',check.model_dump(),identity)
        snap('fault_committed_state'); model.teacher_fail=False
        before=sum(schema is Evaluation for _,schema in model.calls)
        started=time.perf_counter()
        resumed=run(service,current,model,'继续',check.model_dump())
        evidence['recovery_ms']=(time.perf_counter()-started)*1000
        assert evidence['recovery_ms']<10000
        assert resumed.learningFlow.current==1
        assert before==sum(schema is Evaluation for _,schema in model.calls)==1
        assert count(service,t.learning_records,sid)==1
        with service.engine.connect() as db:
            saved=db.execute(sa.select(t.agent_checks).where(t.agent_checks.c.id==check.id)).mappings().one()
        assert saved['answer']=='比较' and saved['status']=='completed'
        final=run(service,current,model,'比较',resumed.check.model_dump())
        assert final.learningFlow.phase=='completed' and count(service,t.learning_records,sid)==2
    elif scenario in 'CD':
        ws=WorkflowStore(service); ws.acquire(sid,'A')
        _,a,_=service.claim_check(*args)
        rid,ra,_=service.start(sid,'lease-case','teacher','fixture',{'task':'fixed'})
        for table,ident in ((t.agent_checks,check.id),(t.agent_runs,rid)):
            expire(service,table,ident)
        with service.engine.begin() as db:
            db.execute(t.learning_flows.update().where(t.learning_flows.c.conversation_id==sid).values(lease_until_ms=0))
        snap('expired_A'); started=time.perf_counter()
        flow=ws.acquire(sid,'B'); _,b,_=service.claim_check(*args)
        _,rb,_=service.start(sid,'lease-case','teacher','fixture',{'task':'fixed'})
        snap('taken_by_B')
        if scenario=='D':
            for stale in (lambda:ws.save(sid,'A',flow),lambda:service.finish_check(check.id,a,{'winner':'A'}),lambda:service.finish(rid,ra,{'winner':'A'},[])):
                evidence['stale_attempts']+=1
                with pytest.raises(HTTPException) as err: stale()
                assert err.value.status_code==409
                evidence['blocked']+=1
            snap('after_stale_attempts')
            with service.engine.connect() as db:
                assert db.execute(sa.select(t.agent_checks.c.lease_token).where(t.agent_checks.c.id==check.id)).scalar_one()==b
                assert db.execute(sa.select(t.agent_runs.c.lease_token).where(t.agent_runs.c.id==rid)).scalar_one()==rb
                assert db.execute(sa.select(t.learning_flows.c.lease_token).where(t.learning_flows.c.conversation_id==sid)).scalar_one()=='B'
        # Return the check to open through the real guarded finish path; resume normal business.
        service.finish_check(check.id,b,None); service.finish(rid,rb,{'winner':'B'},[])
        ws.save(sid,'B',flow); ws.release(sid,'B')
        resumed=run(service,current,model,'继续',check.model_dump())
        final=run(service,current,model,'比较',resumed.check.model_dump())
        evidence['recovery_ms']=(time.perf_counter()-started)*1000
        assert evidence['recovery_ms']<10000 and final.learningFlow.phase=='completed'
        with service.engine.connect() as db:
            assert db.execute(sa.select(t.agent_runs.c.result).where(t.agent_runs.c.id==rid)).scalar_one()=={'winner':'B'}
        assert count(service,t.learning_records,sid)==2
    else:
        barrier=Barrier(2)
        def claim(_):
            barrier.wait(timeout=5)
            try:return service.claim_check(*args)[1]
            except HTTPException as err:
                assert err.status_code==409
                return None
        with ThreadPoolExecutor(2) as pool: tokens=list(pool.map(claim,range(2)))
        assert sum(x is not None for x in tokens)==1
        service.finish_check(check.id,next(x for x in tokens if x),None)
        identity=uuid.uuid4().hex
        result=run(service,current,model,'比较',check.model_dump(),identity)
        calls=len(model.calls),len(model.teacher_calls)
        duplicate=run(service,current,model,'比较',check.model_dump(),identity)
        assert duplicate.model_dump()==result.model_dump()
        assert calls==(len(model.calls),len(model.teacher_calls))
        with pytest.raises(HTTPException) as err: run(service,current,model,'不同内容',check.model_dump(),identity)
        assert err.value.status_code==409
        with pytest.raises(HTTPException):service.claim_check(*args[:-1],'不同内容')
        assert count(service,t.learning_records,sid)==1
    evidence['evaluation_calls']=sum(schema is Evaluation for _,schema in model.calls)
