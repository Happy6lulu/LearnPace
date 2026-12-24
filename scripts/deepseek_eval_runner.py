"""Controlled evaluation infrastructure. No network access without --authorize-paid.

Uses isolated TEST_DATABASE_URL and production DeepSeek/LearningAgents. Artifacts
are private and kept under data/test-runs. Never point this runner at user data.
"""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import uuid
import re
import sqlalchemy as sa
from backend.db import schema as tables
from backend.eval_ledger import Ledger
from dataclasses import replace
import httpx
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy.engine import make_url
from backend.agent_contracts import CheckDraft
from backend.agent_store import AgentStore
from backend.agent_trace import RequestTrace,current_trace,span
from backend.app import ChatReply,DeepSeek,PlanReply,Settings
from backend.db import database_url,make_engine
from backend.db.store import ArchiveStore
from backend.learning_agents import LearningAgents
from backend.learning_workflow import course, source_hash
from backend.workflow_contracts import LearningFlow
from backend.agent_contracts import Curriculum, PublicCheck
from backend.workflow_store import WorkflowStore
from backend.teaching_graph import compact_body
from backend.trace_store import TraceStore
from backend.test_learning_agents import request
from backend.test_mysql import notebook,save
from scripts.deepseek_eval_preflight import DATA,IDS,MODEL,preflight

ROOT=Path(__file__).resolve().parents[1]
FORMAL_SELECTION=ROOT/'evals/learning-quality-formal-review-selection.json'
FORMAL_IDS_SHA256='8e990c646f24ac15f0d448a7668c1d4cc9074f68573a0a67c5bba4c9fa8e81da'

def allowed_case_ids():
    selection=json.loads(FORMAL_SELECTION.read_text(encoding='utf-8'))
    ids=selection['candidate_ids']
    encoded=json.dumps(ids,ensure_ascii=False,separators=(',',':')).encode('utf-8')
    if len(ids)!=30 or len(set(ids))!=30 or hashlib.sha256(encoded).hexdigest()!=FORMAL_IDS_SHA256:
        raise ValueError('Formal evaluation case list changed')
    return frozenset(ids)
MAX_CASES=8
MAX_CALLS=16
MAX_INPUT_BYTES=12000
MAX_OUTPUT=3000
# Peak cache-miss prices USD / million tokens (2026-11-18); reconfirm before use.
INPUT_RATE=1.32
OUTPUT_RATE=3.96

class BudgetStop(Exception):pass

class Budget:
    def __init__(self,max_calls=MAX_CALLS,max_cost=1.0):
        if not 1<=max_calls<=MAX_CALLS or not 0<max_cost<=1.0:raise ValueError('Invalid budget')
        self.max_calls=max_calls;self.max_cost=max_cost;self.calls=0;self.estimated=0.0;self.usage=[];self.uncertain=False
    def reserve(self,payload):
        size=len(json.dumps(payload,ensure_ascii=False).encode('utf-8'))
        # 4x UTF-8 bytes is a conservative *proxy*, not a provider guarantee.
        estimate=(4*size*INPUT_RATE+MAX_OUTPUT*OUTPUT_RATE)/1_000_000
        if size>MAX_INPUT_BYTES or self.uncertain or self.calls>=self.max_calls or self.estimated+estimate>self.max_cost:
            raise BudgetStop('Application budget exhausted or usage unknown')
        self.calls+=1
        return estimate
    def finish(self,reservation,response):
        try:
            u=response.json()['usage']; inp=u['prompt_tokens'];out=u['completion_tokens']
            if type(inp)!=int or type(out)!=int or min(inp,out)<0:raise ValueError()
            cost=(inp*INPUT_RATE+out*OUTPUT_RATE)/1_000_000
            self.estimated+=cost;self.usage.append({'prompt_tokens':inp,'completion_tokens':out,'estimated_usd':cost})
        except (ValueError,KeyError,TypeError):
            self.uncertain=True;self.estimated+=reservation;self.usage.append({'status':'unknown'})

class ControlledDeepSeek(DeepSeek):
    def __init__(self,settings,client,budget,role='main',journal=None,case_id=None,replay=None,fault=None):
        super().__init__(settings,client,role);self.budget=budget;self.journal=journal;self.case_id=case_id;self.replay=replay if replay is not None else [];self.fault=fault
    def for_role(self,role):return ControlledDeepSeek(self.settings.for_role(role),self.client,self.budget,role,self.journal,self.case_id,self.replay,self.fault)
    async def request_completion(self,payload,sink=None,timeout=None):
        payload={**payload,'model':MODEL,'temperature':0,'max_tokens':MAX_OUTPUT}
        encoded=json.dumps(payload,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
        digest=hashlib.sha256(encoded).hexdigest()
        if self.replay:
            saved=self.replay.pop(0)
            if saved['payload_hash']!=digest:raise RuntimeError('Saved response does not match current request')
            return httpx.Response(200,json=saved['response'])
        trace=current_trace.get()
        try:ident,reservation=self.journal.reserve(self.case_id,payload,trace.id if trace else None,self.budget.max_calls,self.budget.max_cost,INPUT_RATE,OUTPUT_RATE,MAX_OUTPUT,MAX_INPUT_BYTES)
        except RuntimeError as error:raise BudgetStop(str(error)) from None
        if self.fault:self.fault('before_send')
        self.journal.call(ident,status='SENDING')
        try:
            response=await super().request_completion(payload,sink,timeout)
            if trace and trace.spans:
                with self.journal.engine.begin() as db:
                    db.execute(tables.agent_traces.update().where(tables.agent_traces.c.id==trace.id).values(data={'traceId':trace.id,'sessionId':trace.session_id,'spans':trace.spans,'droppedSpans':trace.dropped}))
            if self.fault:self.fault('after_send')
            envelope=response.json()
            usage=envelope.get('usage') or {};a=usage.get('prompt_tokens');b=usage.get('completion_tokens')
            if type(a)!=int or type(b)!=int or min(a,b)<0:
                self.journal.call(ident,status='UNKNOWN');raise BudgetStop('Usage unknown; human review required')
            actual=(a*INPUT_RATE+b*OUTPUT_RATE)/1_000_000
            self.journal.call(ident,status='RETURNED',actual_usd=actual,response=envelope)
            self.budget.calls+=1;self.budget.estimated+=actual;self.budget.usage.append({'prompt_tokens':a,'completion_tokens':b,'estimated_usd':actual})
            if self.fault:self.fault('after_response_saved')
            return response
        except BaseException:
            # RETURNED responses survive a crash; only SENDING transitions to UNKNOWN.
            with self.journal.engine.begin() as db:
                db.execute(tables.eval_calls.update().where(tables.eval_calls.c.id==ident,tables.eval_calls.c.status=='SENDING').values(status='UNKNOWN'))
            raise

def isolated_engine():
    url=database_url(True);dev=database_url()
    if not url:raise RuntimeError('TEST_DATABASE_URL is required')
    parsed=make_url(url)
    if parsed.drivername!='mysql+pymysql' or not (parsed.database or '').endswith('_test'):raise RuntimeError('Dedicated MySQL *_test database required')
    if dev:
        other=make_url(dev)
        if (parsed.host,parsed.port or 3306,parsed.database)==(other.host,other.port or 3306,other.database):raise RuntimeError('Test DB must differ from development DB')
    return make_engine(url)

async def run_campaign(*,authorized=False,transport=None,case_ids=None,max_calls=MAX_CALLS,max_cost=1.0,output_dir=None,run_id=None,fault_hook=None,acknowledge_unknown=None,accept_duplicate_billing=False):
    if not authorized and transport is None:raise PermissionError('Paid calls require explicit --authorize-paid')
    if transport is not None and not isinstance(transport,httpx.MockTransport):raise ValueError('Only MockTransport is allowed')
    if fault_hook and transport is None:raise ValueError('Fault injection is restricted to mock runs')
    ids=list(case_ids or IDS)
    if len(ids)>MAX_CASES or not ids or len(set(ids))!=len(ids) or any(i not in allowed_case_ids() for i in ids):raise ValueError('Invalid case selection')
    budget=Budget(max_calls,max_cost);engine=isolated_engine();run_id=run_id or uuid.uuid4().hex
    if not re.fullmatch(r'[a-f0-9]{32}',run_id):raise ValueError('Invalid run ID')
    output=Path(output_dir or ROOT/'data/test-runs'/'deepseek-eval-runs'/run_id)
    output_existed=output.exists()
    output.mkdir(parents=True,exist_ok=True)
    dataset=json.loads(DATA.read_text(encoding='utf-8'));rows={r['id']:r for r in dataset['cases']}
    dataset_hash=hashlib.sha256(DATA.read_bytes()).hexdigest()
    config={'mode':'mock' if transport else 'paid','dataset_sha256':dataset_hash,'case_ids':ids,'max_calls':max_calls,'max_cost':max_cost,'model':MODEL,'temperature':0,'max_output':MAX_OUTPUT,'max_input_bytes':MAX_INPUT_BYTES,'prompt_sha256':preflight()['prompt_sha256'],'schema_sha256':preflight()['schema_sha256'],'input_rate':INPUT_RATE,'output_rate':OUTPUT_RATE,'runner_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'agent_sha256':hashlib.sha256((ROOT/'backend/learning_agents.py').read_bytes()).hexdigest(),'ledger_sha256':hashlib.sha256((ROOT/'backend/eval_ledger.py').read_bytes()).hexdigest()}
    settings=Settings.from_environment()
    if transport is not None:settings=Settings(SecretStr('mock-key'),MODEL,assessor_model=MODEL)
    elif not settings.api_key.get_secret_value():raise RuntimeError('DEEPSEEK_API_KEY is not configured')
    settings=replace(settings,model=MODEL,assessor_model=MODEL)
    # MySQL releases the advisory lock automatically on process death.
    lock=engine.connect();lock_name='eval:'+run_id
    if lock.execute(sa.text('SELECT GET_LOCK(:name, 0)'),{'name':lock_name}).scalar()!=1:
        lock.close();engine.dispose();raise RuntimeError('Campaign is already running')
    journal=Ledger(engine,run_id)
    try:
        with engine.connect() as db:exists=db.execute(sa.select(tables.eval_runs.c.id).where(tables.eval_runs.c.id==run_id)).first()
        if not exists:
            if output_existed:raise RuntimeError('Output exists but run ledger is missing; manual review required')
            journal.create(config)
        else:
            existing,_,_=journal.read()
            if existing['config']!=config:raise RuntimeError('Frozen run configuration differs')
            journal.recover()
        _,case_states,calls=journal.read()
        if [case['case_id'] for case in case_states]!=ids:raise RuntimeError('Run ledger has missing or unexpected cases; manual review required')
        unknown=[x for x in calls if x['status']=='UNKNOWN']
        if acknowledge_unknown:
            if not accept_duplicate_billing or len(unknown)!=1 or unknown[0]['id']!=acknowledge_unknown:
                raise RuntimeError('Explicit duplicate-billing acceptance and exact UNKNOWN call ID required')
            journal.call(acknowledge_unknown,status='ACKNOWLEDGED',response={'accepted_duplicate_billing_risk':True})
            _,case_states,calls=journal.read();unknown=[]
        if unknown:
            with engine.begin() as db:db.execute(tables.eval_runs.update().where(tables.eval_runs.c.id==run_id).values(status='UNKNOWN'))
            return {'run_id':run_id,'status':'UNKNOWN','unknown_call_ids':[x['id'] for x in unknown],'cases':case_states,'calls':len(calls),'formal_metrics':None}
        with engine.begin() as db:db.execute(tables.eval_runs.update().where(tables.eval_runs.c.id==run_id).values(status='RUNNING'))
        async with httpx.AsyncClient(transport=transport,timeout=60) as client:
            for state in case_states:
                case_id=state['case_id'];index=state['ordinal'];row=rows[case_id]
                if state['status']=='COMPLETED':continue
                context=state['context']
                if not context:
                    learner='eval-'+run_id+'-'+str(index)
                    book=notebook();book['current']['source']=''
                    context={'learner':learner,'book':book,'current':book['current'],'check':None}
                    # Record the deterministic setup before creating any user/session rows.
                    journal.case(case_id,status='RUNNING',context=context)
                    if fault_hook:fault_hook('after_context')
                learner=context['learner'];current=context['current'];check=context.get('check')
                agents_store=AgentStore(engine,learner)
                # This run holds the MySQL lock: abandon only this case's dead leases.
                with engine.begin() as db:
                    for table in (tables.learning_flows,tables.agent_runs,tables.agent_checks):
                        db.execute(table.update().where(table.c.learner_id==learner,table.c.conversation_id==current['id']).values(lease_until_ms=0))
                if not check:
                    archive=ArchiveStore(engine,learner)
                    save(archive,context['book'],op=run_id+'-init'+str(index))
                    if fault_hook:fault_hook('after_archive')
                    body=request(current,row['answer'])
                    fingerprint=compact_body(body).context['sourceHash']
                    curriculum=Curriculum(goal=row['knowledge_point'],steps=[{'title':row['knowledge_point'],'goal':row['question'],'criteria':row['criteria']}])
                    flow=LearningFlow(**course(curriculum).model_dump(),sourceHash=source_hash(body))
                    check=agents_store.create_check(current['id'],flow.steps[0].id,fingerprint,CheckDraft(question=row['question'],criteria=row['criteria']))
                    if fault_hook:fault_hook('after_check')
                    flow.pendingCheck=PublicCheck.model_validate(check);flow.phase='awaiting-answer'
                    checkpoints=WorkflowStore(agents_store);lease=uuid.uuid4().hex;checkpoints.acquire(current['id'],lease)
                    try:checkpoints.save(current['id'],lease,flow)
                    finally:checkpoints.release(current['id'],lease)
                    context={**context,'check':check}
                    journal.case(case_id,status='RUNNING',context=context)
                _,_,calls=journal.read()
                replay=[x for x in calls if x['case_id']==case_id and x['status']=='RETURNED']
                trace=RequestTrace()
                context={**context,'trace_ids':[*context.get('trace_ids',[]),trace.id]}
                journal.case(case_id,status='RUNNING',context=context)
                token=current_trace.set(trace)
                async def teacher(_):return ChatReply(reply='请继续作答。')
                model=ControlledDeepSeek(settings,client,budget,journal=journal,case_id=case_id,replay=replay,fault=fault_hook)
                async def invoke(text,pending,request_id):
                    return await LearningAgents(model,agents_store,teacher,ChatReply,PlanReply).run(request(current,text,pending,request_id))
                item={'id':case_id,'learner':learner,'session_id':current['id'],'check_id':check['id'],'trace_id':trace.id}
                try:
                    with span('eval.case',runId=run_id,caseId=case_id):
                        # Persist a running trace before any possible HTTP call.
                        trace.session_id=current['id'];TraceStore(engine,learner).save(trace)
                        if row['hinted']:
                            hinted=await invoke('给个提示',check,run_id+'-h'+str(index))
                            check=hinted.check.model_dump()
                        result=await invoke(row['answer'],check,run_id+'-a'+str(index))
                        item['final']=result.assessment.model_dump()
                        item['audit']=agents_store.evaluation_audit(current['id'],check['id'])
                        item['status']='completed'
                        if fault_hook:fault_hook('before_result_save')
                        journal.case(case_id,status='COMPLETED',result=item)
                except Exception as error:
                    item['status']='budget_stopped' if isinstance(error,BudgetStop) else 'failed';item['error_type']=type(error).__name__
                    item['audit']=agents_store.evaluation_audit(current['id'],check['id'])
                    journal.case(case_id,status='BLOCKED',result=item)
                finally:
                    current_trace.reset(token)
                    # Replace the pre-send snapshot after normal completion.
                    with engine.begin() as db:
                        db.execute(tables.agent_traces.update().where(tables.agent_traces.c.id==trace.id,tables.agent_traces.c.learner_id==learner).values(ended_ms=trace.spans[0]['endedAt'],status=trace.spans[0]['status'],data={'traceId':trace.id,'sessionId':current['id'],'spans':trace.spans,'droppedSpans':trace.dropped}))
                if item['status']!='completed':break
        _,states,calls=journal.read()
        status='completed' if all(x['status']=='COMPLETED' for x in states) else ('UNKNOWN' if any(x['status']=='UNKNOWN' for x in calls) else 'stopped')
        results={'run_id':run_id,'status':status,'calls':len([x for x in calls if x['status']!='CANCELLED']),'estimated_cost_usd':sum(x['actual_usd'] if x['actual_usd'] is not None else x['reserved_usd'] for x in calls),'usage_uncertain':any(x['status']=='UNKNOWN' for x in calls),'cases':[x['result'] for x in states if x['result']],'formal_metrics':None}
        with engine.begin() as db:db.execute(tables.eval_runs.update().where(tables.eval_runs.c.id==run_id).values(status=status.upper()))
        temp=output/'result.tmp';temp.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(temp,output/'result.json')
        return results
    finally:
        try:lock.execute(sa.text('SELECT RELEASE_LOCK(:name)'),{'name':lock_name})
        finally:lock.close();engine.dispose()

def main():
    p=argparse.ArgumentParser();p.add_argument('--authorize-paid',action='store_true');p.add_argument('--max-calls',type=int,default=MAX_CALLS);p.add_argument('--max-cost-usd',type=float,default=1.0);p.add_argument('--run-id');p.add_argument('--case-id',action='append');p.add_argument('--acknowledge-unknown');p.add_argument('--accept-duplicate-billing-risk',action='store_true')
    args=p.parse_args()
    run_id=args.run_id or uuid.uuid4().hex
    print(json.dumps({'run_id':run_id,'status':'starting'}),flush=True)
    result=asyncio.run(run_campaign(authorized=args.authorize_paid,case_ids=args.case_id,max_calls=args.max_calls,max_cost=args.max_cost_usd,run_id=run_id,acknowledge_unknown=args.acknowledge_unknown,accept_duplicate_billing=args.accept_duplicate_billing_risk))
    print(json.dumps({'run_id':result['run_id'],'status':result['status'],'calls':result['calls'],'estimated_cost_usd':result.get('estimated_cost_usd'),'unknown_call_ids':result.get('unknown_call_ids',[])}))
if __name__=='__main__':main()
