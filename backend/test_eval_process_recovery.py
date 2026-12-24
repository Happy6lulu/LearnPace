"""Actual process death with MySQL and mocked model HTTP."""
import json,os,subprocess,sys,uuid
import pytest
import sqlalchemy as sa
from pathlib import Path
from backend.db import schema as t
from backend.test_mysql import engine

@pytest.mark.parametrize('fault,expected_first,expected_final,expected_sends',[
    ('before_send','PREPARED','completed',1),
    ('after_send','SENDING','UNKNOWN',1),
    ('after_response_saved','RETURNED','completed',1),
    ('before_result_save','RETURNED','completed',1),
])
def test_process_death_and_recovery(engine,tmp_path,fault,expected_first,expected_final,expected_sends):
    run=uuid.uuid4().hex;output=tmp_path/'result';marker=tmp_path/'sent'
    args=[sys.executable,'-m','backend.eval_fault_worker',run,fault,str(output),str(marker)]
    crashed=subprocess.run(args,capture_output=True,text=True,timeout=60)
    assert crashed.returncode==77,crashed.stderr
    with engine.connect() as db:
        calls=db.execute(sa.select(t.eval_calls).where(t.eval_calls.c.run_id==run)).mappings().all()
        assert len(calls)==1 and calls[0]['status']==expected_first and calls[0]['reserved_usd']>0
        trace=db.execute(sa.select(t.agent_traces).where(t.agent_traces.c.id==calls[0]['trace_id'])).mappings().one()
        assert trace['status']=='running'
        original_trace_id=trace['id']
    args[4]='none'
    resumed=subprocess.run(args,capture_output=True,text=True,timeout=60)
    assert resumed.returncode==0,resumed.stderr
    result=json.loads(resumed.stdout.strip().splitlines()[-1])
    assert result['status']==expected_final
    assert (len(marker.read_text().splitlines()) if marker.exists() else 0)==expected_sends
    with engine.connect() as db:
        calls=db.execute(sa.select(t.eval_calls).where(t.eval_calls.c.run_id==run)).mappings().all()
        states=db.execute(sa.select(t.eval_cases).where(t.eval_cases.c.run_id==run)).mappings().all()
        assert len(states)==1
        old_trace=db.execute(sa.select(t.agent_traces).where(t.agent_traces.c.id==original_trace_id)).mappings().one()
        assert old_trace['status']=='interrupted'
        if fault!='before_send':assert any(s['name']=='model.http' for s in old_trace['data']['spans'])
        if expected_final=='UNKNOWN':
            assert calls[0]['status']=='UNKNOWN' and states[0]['status']!='COMPLETED'
        else:
            assert states[0]['status']=='COMPLETED' and states[0]['result']['audit']['attempts']
            assert sum(x['status']=='RETURNED' for x in calls)==1
            replay=subprocess.run(args,capture_output=True,text=True,timeout=60)
            assert replay.returncode==0 and json.loads(replay.stdout.strip().splitlines()[-1])['status']=='completed'
            assert len(marker.read_text().splitlines())==expected_sends


def test_unknown_needs_specific_explicit_authorization(engine,tmp_path):
    run=uuid.uuid4().hex;output=tmp_path/'result';marker=tmp_path/'sent'
    args=[sys.executable,'-m','backend.eval_fault_worker',run,'after_send',str(output),str(marker)]
    assert subprocess.run(args,capture_output=True,timeout=60).returncode==77
    args[4]='none'
    blocked=subprocess.run(args,capture_output=True,text=True,timeout=60)
    assert json.loads(blocked.stdout.strip().splitlines()[-1])['status']=='UNKNOWN'
    with engine.connect() as db:
        row=db.execute(sa.select(t.eval_calls).where(t.eval_calls.c.run_id==run)).mappings().one()
        identity=row['id']
    assert len(marker.read_text().splitlines())==1
    wrong=subprocess.run(args+['0'*32],capture_output=True,text=True,timeout=60)
    assert wrong.returncode!=0 and len(marker.read_text().splitlines())==1
    accepted=subprocess.run(args+[identity],capture_output=True,text=True,timeout=60)
    assert accepted.returncode==0,accepted.stderr
    assert json.loads(accepted.stdout.strip().splitlines()[-1])['status']=='completed'
    assert len(marker.read_text().splitlines())==2
    with engine.connect() as db:
        calls=db.execute(sa.select(t.eval_calls).where(t.eval_calls.c.run_id==run).order_by(t.eval_calls.c.attempt)).mappings().all()
        assert [r['status'] for r in calls]==['ACKNOWLEDGED','RETURNED']
        assert calls[0]['reserved_usd']>0 and calls[0]['actual_usd'] is None


def test_stale_journal_transition_cannot_replace_unknown(engine):
    from backend.eval_ledger import Ledger
    run=uuid.uuid4().hex;ledger=Ledger(engine,run)
    ledger.create({'case_ids':['V2-JUC-01']})
    ident,_=ledger.reserve('V2-JUC-01',{'question':'test'},None,16,1.0,1.32,3.96,3000,12000)
    ledger.call(ident,status='SENDING')
    ledger.recover()
    with pytest.raises(RuntimeError,match='stale transition'):
        ledger.call(ident,status='RETURNED',actual_usd=0,response={})
    assert ledger.read()[2][0]['status']=='UNKNOWN'

def test_budget_is_persistent_across_ledger_instances(engine):
    from backend.eval_ledger import Ledger
    run=uuid.uuid4().hex;ledger=Ledger(engine,run)
    ledger.create({'case_ids':['V2-JUC-01']})
    ident,_=ledger.reserve('V2-JUC-01',{'x':'a'},None,1,1.0,1.32,3.96,3000,12000)
    ledger.call(ident,status='SENDING');ledger.call(ident,status='RETURNED',response={},actual_usd=.01)
    with pytest.raises(RuntimeError,match='budget'):
        Ledger(engine,run).reserve('V2-JUC-01',{'x':'a'},None,1,1.0,1.32,3.96,3000,12000)

def test_concurrent_process_cannot_acquire_run_lock(engine,tmp_path):
    import asyncio,httpx
    from scripts.deepseek_eval_runner import run_campaign
    run=uuid.uuid4().hex
    with engine.connect() as lock:
        assert lock.execute(sa.text('SELECT GET_LOCK(:n, 0)'),{'n':'eval:'+run}).scalar()==1
        try:
            with pytest.raises(RuntimeError,match='already running'):
                asyncio.run(run_campaign(transport=httpx.MockTransport(lambda req:None),case_ids=['V2-JUC-01'],run_id=run,output_dir=tmp_path/'busy'))
        finally:lock.execute(sa.text('SELECT RELEASE_LOCK(:n)'),{'n':'eval:'+run})

def test_committed_case_is_immutable(engine):
    from backend.eval_ledger import Ledger
    journal=Ledger(engine,uuid.uuid4().hex);journal.create({'case_ids':['V2-JUC-01']})
    journal.case('V2-JUC-01',status='COMPLETED',result={'value':'original'})
    with pytest.raises(RuntimeError,match='cannot be overwritten'):
        journal.case('V2-JUC-01',status='BLOCKED',result={'value':'replacement'})
    assert journal.read()[1][0]['result']=={'value':'original'}


def test_hinted_case_recovers_persisted_response_without_second_call(engine,tmp_path):
    run=uuid.uuid4().hex;output=tmp_path/'result';marker=tmp_path/'sent'
    args=[sys.executable,'-m','backend.eval_fault_worker',run,'after_response_saved',str(output),str(marker),'-','V2-NEW-09']
    crashed=subprocess.run(args,capture_output=True,text=True,timeout=60)
    assert crashed.returncode==77,crashed.stderr
    args[4]='none'
    resumed=subprocess.run(args,capture_output=True,text=True,timeout=60)
    assert resumed.returncode==0,resumed.stderr
    assert json.loads(resumed.stdout.strip().splitlines()[-1])['status']=='completed'
    assert len(marker.read_text().splitlines())==1
    with engine.connect() as db:
        row=db.execute(sa.select(t.eval_cases).where(t.eval_cases.c.run_id==run)).mappings().one()
        assert row['result']['final']['status']=='prompted'
        assert row['result']['audit']['attempts'][0]['hinted'] is True

@pytest.mark.parametrize('fault',['after_context','after_archive','after_check'])
def test_setup_crash_recovers_without_duplicate_call(engine,tmp_path,fault):
    run=uuid.uuid4().hex;output=tmp_path/'result';marker=tmp_path/'sent'
    args=[sys.executable,'-m','backend.eval_fault_worker',run,fault,str(output),str(marker)]
    crashed=subprocess.run(args,capture_output=True,text=True,timeout=60)
    assert crashed.returncode==77,crashed.stderr
    with engine.connect() as db:
        assert not db.execute(sa.select(t.eval_calls.c.id).where(t.eval_calls.c.run_id==run)).first()
        state=db.execute(sa.select(t.eval_cases).where(t.eval_cases.c.run_id==run)).mappings().one()
        assert state['context']['check'] is None
    args[4]='none'
    resumed=subprocess.run(args,capture_output=True,text=True,timeout=60)
    assert resumed.returncode==0,resumed.stderr
    assert json.loads(resumed.stdout.strip().splitlines()[-1])['status']=='completed'
    assert len(marker.read_text().splitlines())==1

def test_existing_reservation_and_completed_case_block_new_call(engine):
    from backend.eval_ledger import Ledger
    journal=Ledger(engine,uuid.uuid4().hex);journal.create({'case_ids':['V2-JUC-01']})
    args=('V2-JUC-01',{'x':'a'},None,16,1.0,1.32,3.96,3000,12000)
    ident,_=journal.reserve(*args)
    with pytest.raises(RuntimeError,match='reserved'):
        journal.reserve(*args)
    journal.call(ident,status='SENDING');journal.call(ident,status='RETURNED',response={},actual_usd=.01)
    journal.case('V2-JUC-01',status='COMPLETED',result={'ok':True})
    with pytest.raises(RuntimeError,match='Completed'):
        journal.reserve(*args)

def test_completed_first_case_is_not_sent_again_after_second_case_crash(engine,tmp_path):
    run=uuid.uuid4().hex;output=tmp_path/'result';marker=tmp_path/'sent'
    args=[sys.executable,'-m','backend.eval_fault_worker',run,'before_send_second',str(output),str(marker),'-','TWO']
    crashed=subprocess.run(args,capture_output=True,text=True,timeout=60)
    assert crashed.returncode==77,crashed.stderr
    assert len(marker.read_text().splitlines())==1
    with engine.connect() as db:
        cases=db.execute(sa.select(t.eval_cases).where(t.eval_cases.c.run_id==run).order_by(t.eval_cases.c.ordinal)).mappings().all()
        assert [c['status'] for c in cases]==['COMPLETED','RUNNING']
    args[4]='none'
    resumed=subprocess.run(args,capture_output=True,text=True,timeout=60)
    assert resumed.returncode==0,resumed.stderr
    assert json.loads(resumed.stdout.strip().splitlines()[-1])['status']=='completed'
    assert len(marker.read_text().splitlines())==2
    with engine.connect() as db:
        calls=db.execute(sa.select(t.eval_calls).where(t.eval_calls.c.run_id==run)).mappings().all()
        assert sum(c['case_id']=='V2-JUC-01' and c['status']=='RETURNED' for c in calls)==1

def test_existing_output_without_ledger_fails_closed(engine,tmp_path):
    import asyncio,httpx
    from scripts.deepseek_eval_runner import run_campaign
    path=tmp_path/'old-output';path.mkdir();run=uuid.uuid4().hex;seen=[]
    def handler(req):seen.append(req);raise AssertionError('must not call provider')
    with pytest.raises(RuntimeError,match='ledger is missing'):
        asyncio.run(run_campaign(transport=httpx.MockTransport(handler),case_ids=['V2-JUC-01'],run_id=run,output_dir=path))
    assert not seen

def test_resume_updates_run_status_before_new_attempt(engine,tmp_path):
    run=uuid.uuid4().hex;output=tmp_path/'result';marker=tmp_path/'sent'
    args=[sys.executable,'-m','backend.eval_fault_worker',run,'after_context',str(output),str(marker)]
    assert subprocess.run(args,capture_output=True,timeout=60).returncode==77
    with engine.begin() as db:
        db.execute(t.eval_runs.update().where(t.eval_runs.c.id==run).values(status='STOPPED'))
    args[4]='before_send'
    resumed=subprocess.run(args,capture_output=True,text=True,timeout=60)
    assert resumed.returncode==77,resumed.stderr
    with engine.connect() as db:
        status=db.execute(sa.select(t.eval_runs.c.status).where(t.eval_runs.c.id==run)).scalar_one()
        assert status=='RUNNING'
