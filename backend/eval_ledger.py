"""MySQL-backed, fail-closed journal for one isolated evaluation campaign."""
import hashlib,json,time,uuid
import sqlalchemy as sa
from backend.db import schema as t

class Ledger:
    def __init__(self,engine,run_id):self.engine,self.run_id=engine,run_id
    def create(self,config):
        with self.engine.begin() as db:
            db.execute(t.eval_runs.insert().values(id=self.run_id,config=config,status='RUNNING',created_ms=time.time_ns()//1000000))
            for i,c in enumerate(config['case_ids']):db.execute(t.eval_cases.insert().values(id=uuid.uuid4().hex,run_id=self.run_id,case_id=c,ordinal=i,status='PENDING'))
    def read(self):
        with self.engine.connect() as db:
            run=db.execute(sa.select(t.eval_runs).where(t.eval_runs.c.id==self.run_id)).mappings().one()
            cases=[dict(r) for r in db.execute(sa.select(t.eval_cases).where(t.eval_cases.c.run_id==self.run_id).order_by(t.eval_cases.c.ordinal)).mappings()]
            calls=[dict(r) for r in db.execute(sa.select(t.eval_calls).where(t.eval_calls.c.run_id==self.run_id).order_by(t.eval_calls.c.case_id,t.eval_calls.c.attempt)).mappings()]
        return dict(run),cases,calls
    def case(self,case_id,**fields):
        with self.engine.begin() as db:
            changed=db.execute(t.eval_cases.update().where(t.eval_cases.c.run_id==self.run_id,
                t.eval_cases.c.case_id==case_id,t.eval_cases.c.status!='COMPLETED').values(**fields)).rowcount
            if changed!=1:raise RuntimeError('Completed case cannot be overwritten')
    def reserve(self,case_id,payload,trace_id,max_calls,max_cost,rate_in,rate_out,max_output,max_input):
        encoded=json.dumps(payload,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
        if len(encoded)>max_input:raise RuntimeError('Input budget exceeded')
        reserve=(4*len(encoded)*rate_in+max_output*rate_out)/1_000_000
        digest=hashlib.sha256(encoded).hexdigest()
        with self.engine.begin() as db:
            db.execute(sa.select(t.eval_runs.c.id).where(t.eval_runs.c.id==self.run_id).with_for_update()).one()
            calls=list(db.execute(sa.select(t.eval_calls).where(t.eval_calls.c.run_id==self.run_id)).mappings())
            if any(x['status'] in ('UNKNOWN','SENDING','PREPARED') for x in calls):raise RuntimeError('Uncertain or reserved request requires human review')
            status=db.execute(sa.select(t.eval_cases.c.status).where(t.eval_cases.c.run_id==self.run_id,t.eval_cases.c.case_id==case_id).with_for_update()).scalar_one()
            if status=='COMPLETED':raise RuntimeError('Completed case cannot be called')
            if len(calls)>=max_calls or sum(x['actual_usd'] if x['actual_usd'] is not None else x['reserved_usd'] for x in calls)+reserve>max_cost:raise RuntimeError('Application budget exhausted')
            attempt=1+sum(x['case_id']==case_id for x in calls)
            ident=uuid.uuid4().hex
            db.execute(t.eval_calls.insert().values(id=ident,run_id=self.run_id,case_id=case_id,attempt=attempt,status='PREPARED',reserved_usd=reserve,payload_hash=digest,trace_id=trace_id))
        return ident,reserve
    def call(self,ident,**fields):
        expected={'SENDING':'PREPARED','RETURNED':'SENDING','ACKNOWLEDGED':'UNKNOWN','UNKNOWN':'SENDING'}.get(fields.get('status'))
        with self.engine.begin() as db:
            statement=t.eval_calls.update().where(t.eval_calls.c.id==ident,t.eval_calls.c.run_id==self.run_id)
            if expected:statement=statement.where(t.eval_calls.c.status==expected)
            changed=db.execute(statement.values(**fields)).rowcount
            if changed!=1:raise RuntimeError('Call journal state changed; refusing stale transition')
    def recover(self):
        with self.engine.begin() as db:
            db.execute(t.eval_calls.update().where(t.eval_calls.c.run_id==self.run_id,t.eval_calls.c.status=='SENDING').values(status='UNKNOWN'))
            trace_ids=list(db.execute(sa.select(t.eval_calls.c.trace_id).where(t.eval_calls.c.run_id==self.run_id,t.eval_calls.c.trace_id.is_not(None))).scalars())
            contexts=db.execute(sa.select(t.eval_cases.c.context).where(t.eval_cases.c.run_id==self.run_id)).scalars()
            for context in contexts:
                if context:trace_ids.extend(context.get('trace_ids',[]))
            for row in db.execute(sa.select(t.agent_traces).where(t.agent_traces.c.id.in_(trace_ids),t.agent_traces.c.status=='running')).mappings():
                data=dict(row['data']);spans=data.get('spans',[])
                if spans and spans[0]['status']=='running':
                    spans[0]['status']='interrupted';spans[0]['endedAt']=time.time_ns()//1000000
                db.execute(t.agent_traces.update().where(t.agent_traces.c.id==row['id']).values(status='interrupted',ended_ms=time.time_ns()//1000000,data=data))
            # PREPARED was committed before the process could enter the HTTP call.
            db.execute(t.eval_calls.update().where(t.eval_calls.c.run_id==self.run_id,t.eval_calls.c.status=='PREPARED').values(status='CANCELLED',actual_usd=0))
