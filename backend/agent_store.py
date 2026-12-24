"""Single authority for agent executions and pre-answer assessment state."""
import hashlib
import json
import time
import uuid
import sqlalchemy as sa
from fastapi import HTTPException
from backend.db import schema as t,DEFAULT_LEARNER
from backend.db.store import key,rows
from backend.agent_trace import traced,annotate


def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
def now():return int(time.time()*1000)

class AgentStore:
    def __init__(self,engine,learner=DEFAULT_LEARNER):self.engine,self.learner=engine,learner
    def owner(self,db,sid):
        if not rows(db,t.conversations,t.conversations.c.id==sid,t.conversations.c.learner_id==self.learner):raise HTTPException(404,'学习对话不存在，请先保存后重试。')
    @traced('save.agent_run.start')
    def start(self,sid,request_id,role,model,payload,parent=None):
        identity=key(self.learner,sid,request_id);stamp=now();token=uuid.uuid4().hex
        annotate(runId=identity,parentRunId=parent,role=role,model=model)
        with self.engine.begin() as db:
            db.execute(sa.select(t.learners.c.id).where(t.learners.c.id==self.learner).with_for_update()).first()
            self.owner(db,sid)
            previous=rows(db,t.agent_runs,t.agent_runs.c.id==identity)
            if previous:
                record=previous[0]
                if record['request_hash']!=digest(payload):raise HTTPException(409,'同一执行标识不能用于不同问题。')
                if record['status']=='succeeded':
                    annotate(cacheHit=True,reusedTraceIds=list(dict.fromkeys(
                        event['traceId'] for event in (record['trace'] or []) if event.get('traceId')))[:5])
                    return identity,None,record['result']
                if record['status']=='running' and record['lease_until_ms']>stamp:raise HTTPException(409,'这条学习请求仍在处理中，请稍后重试。')
                db.execute(t.agent_runs.update().where(t.agent_runs.c.id==identity).values(status='running',model=model,prompt_version='learning-memory-v5',lease_token=token,lease_until_ms=stamp+180000,updated_ms=stamp,error=None))
            else:
                db.execute(t.agent_runs.insert().values(id=identity,learner_id=self.learner,conversation_id=sid,parent_id=parent,role=role,status='running',request_hash=digest(payload),model=model,prompt_version='learning-memory-v5',input=payload,lease_token=token,lease_until_ms=stamp+180000,created_ms=stamp,updated_ms=stamp))
        return identity,token,None
    @traced('save.agent_run.finish')
    def finish(self,identity,token,result,trace,error=None):
        annotate(runId=identity,savedStatus='failed' if error else 'succeeded')
        with self.engine.begin() as db:
            changed=db.execute(t.agent_runs.update().where(t.agent_runs.c.id==identity,t.agent_runs.c.learner_id==self.learner,t.agent_runs.c.lease_token==token,t.agent_runs.c.status=='running',t.agent_runs.c.lease_until_ms>now()).values(status='failed' if error else 'succeeded',result=result,trace=trace,error=error,lease_token=None,lease_until_ms=None,updated_ms=now())).rowcount
            if not changed:raise HTTPException(409,'执行结果已过时，请重新发送问题。')
    def public_check(self,record):return {'id':record['id'],'topicId':record['topic_id'],'question':record['question'],'hinted':bool(record['hinted'])}
    def create_check(self,sid,topic,source_hash,draft):
        identity=uuid.uuid4().hex;stamp=now()
        with self.engine.begin() as db:
            db.execute(sa.select(t.learners.c.id).where(t.learners.c.id==self.learner).with_for_update()).first()
            self.owner(db,sid)
            db.execute(t.agent_checks.update().where(t.agent_checks.c.conversation_id==sid,t.agent_checks.c.learner_id==self.learner,t.agent_checks.c.status.in_(['open','evaluating'])).values(status='superseded',lease_token=None,lease_until_ms=None,updated_ms=stamp))
            db.execute(t.agent_checks.insert().values(id=identity,learner_id=self.learner,conversation_id=sid,topic_id=topic,source_hash=source_hash,question=draft.question,criteria=draft.criteria,source_quote=draft.sourceQuote,hinted=False,status='open',created_ms=stamp,updated_ms=stamp))
            return self.public_check(rows(db,t.agent_checks,t.agent_checks.c.id==identity)[0])
    def check(self,db,identity,sid,topic,source_hash):
        record=db.execute(sa.select(t.agent_checks).where(t.agent_checks.c.id==identity,t.agent_checks.c.learner_id==self.learner,t.agent_checks.c.conversation_id==sid).with_for_update()).mappings().first()
        if not record:raise HTTPException(404,'理解检查不存在或不属于当前对话。')
        if record['topic_id']!=topic or record['source_hash']!=source_hash or record['status'] in ('superseded','skipped'):raise HTTPException(409,'理解检查已过时，请重新发起检查。')
        return record
    def touch_check(self,identity,sid,topic,source_hash,skip=False):
        with self.engine.begin() as db:
            record=self.check(db,identity,sid,topic,source_hash)
            if record['status']!='open':raise HTTPException(409,'该检查已提交，请重新发起检查。')
            db.execute(t.agent_checks.update().where(t.agent_checks.c.id==identity).values(hinted=not skip,status='skipped' if skip else 'open',updated_ms=now()))
            return None if skip else {**self.public_check(record),'hinted':True}
    def submitted_answer(self,identity,sid,topic,source_hash):
        """Read an already submitted answer from the server-owned check, if any."""
        with self.engine.begin() as db:
            record=self.check(db,identity,sid,topic,source_hash)
            if not record['answer_hash'] or record['answer'] is None:return None
            if record['status']=='evaluating' and record['lease_until_ms'] and record['lease_until_ms']>now():
                raise HTTPException(409,'答案正在评估，请稍后继续。')
            return record['answer']

    def claim_check(self,identity,sid,topic,source_hash,answer):
        token=uuid.uuid4().hex;stamp=now();answer_hash=digest(answer)
        with self.engine.begin() as db:
            record=dict(self.check(db,identity,sid,topic,source_hash))
            if record['answer_hash'] and record['answer_hash']!=answer_hash:raise HTTPException(409,'此检查已有提交答案，请重新发起检查后作答。')
            if record['status']=='completed':return record,None,{k:v for k,v in record['result'].items() if k!='_evaluation'}
            if record['status']=='evaluating' and record['lease_until_ms']>stamp:raise HTTPException(409,'答案正在评估，请稍后重试。')
            db.execute(t.agent_checks.update().where(t.agent_checks.c.id==identity).values(status='evaluating',answer_hash=answer_hash,answer=answer,lease_token=token,lease_until_ms=stamp+90000,updated_ms=stamp))
        return record,token,None
    @traced('save.assessment')
    def finish_check(self,identity,token,result=None,audit=None):
        annotate(checkId=identity)
        with self.engine.begin() as db:
            # Persist both tracks under the same execution fence and transaction.
            saved=db.execute(sa.select(t.agent_checks.c.result).where(t.agent_checks.c.id==identity,
                t.agent_checks.c.learner_id==self.learner).with_for_update()).scalar_one_or_none() or {}
            history=saved.get('_evaluation',{})
            if audit is not None:
                history={**history,'attempts':[*history.get('attempts',[]),audit]}
            payload=({**result,'_evaluation':history} if result is not None and history else result)
            if result is None and history:payload={'_evaluation':history}
            changed=db.execute(t.agent_checks.update().where(t.agent_checks.c.id==identity,t.agent_checks.c.learner_id==self.learner,t.agent_checks.c.status=='evaluating',t.agent_checks.c.lease_token==token,t.agent_checks.c.lease_until_ms>now()).values(status='completed' if result else 'open',result=payload,lease_token=None,lease_until_ms=None,updated_ms=now())).rowcount
            if not changed:raise HTTPException(409,'检查结果已过时，未更新学习状态。')
    def evaluation_audit(self,sid,check_id):
        """Owned read for offline evals; legacy checks explicitly have no audit."""
        with self.engine.connect() as db:
            self.owner(db,sid)
            row=db.execute(sa.select(t.agent_checks.c.result).where(t.agent_checks.c.id==check_id,
                t.agent_checks.c.learner_id==self.learner,t.agent_checks.c.conversation_id==sid)).first()
            if row is None:raise HTTPException(404,'评估记录不存在或无权访问。')
            return (row[0] or {}).get('_evaluation')

    def runs(self,sid):
        with self.engine.begin() as db:
            self.owner(db,sid)
            result=db.execute(sa.select(t.agent_runs).where(t.agent_runs.c.conversation_id==sid,t.agent_runs.c.learner_id==self.learner).order_by(t.agent_runs.c.created_ms.desc()).limit(50)).mappings()
            return [{'id':r['id'],'parentId':r['parent_id'],'role':r['role'],'status':r['status'],'model':r['model'],'promptVersion':r['prompt_version'],'createdAt':r['created_ms'],'updatedAt':r['updated_ms'],'error':r['error'],'trace':r['trace'] or []} for r in result]
