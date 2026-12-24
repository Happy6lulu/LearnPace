"""Server-owned checkpoints; browser archive saves cannot replace learning flow state."""
import sqlalchemy as sa
from fastapi import HTTPException
from backend.db import schema as t
from backend.db.store import key
from backend.agent_store import now
from backend.workflow_contracts import LearningFlow
from backend.agent_trace import traced,annotate


class WorkflowStore:
    def __init__(self, agent_store):
        self.agents=agent_store
        self.engine,self.learner=agent_store.engine,agent_store.learner

    def acquire(self,sid,token):
        identity=key(self.learner,sid,'learning-flow')
        with self.engine.begin() as db:
            db.execute(sa.select(t.learners.c.id).where(t.learners.c.id==self.learner).with_for_update()).first()
            self.agents.owner(db,sid)
            record=db.execute(sa.select(t.learning_flows).where(t.learning_flows.c.id==identity).with_for_update()).mappings().first()
            if record:
                if record['lease_token'] and record['lease_until_ms']>now():
                    raise HTTPException(409,'当前学习步骤正在处理中，请稍后重试。')
                db.execute(t.learning_flows.update().where(t.learning_flows.c.id==identity).values(lease_token=token,lease_until_ms=now()+180000))
            else:
                db.execute(t.learning_flows.insert().values(id=identity,learner_id=self.learner,conversation_id=sid,state=None,lease_token=token,lease_until_ms=now()+180000,updated_ms=now()))
        return LearningFlow.model_validate(record['state']) if record and record['state'] else None

    @traced('save.checkpoint')
    def save(self,sid,token,flow):
        annotate(revision=flow.revision+1,phase=flow.phase)
        saved=flow.model_copy(update={'revision':flow.revision+1})
        with self.engine.begin() as db:
            changed=db.execute(t.learning_flows.update().where(t.learning_flows.c.conversation_id==sid,
                t.learning_flows.c.learner_id==self.learner,t.learning_flows.c.lease_token==token,
                t.learning_flows.c.lease_until_ms>now()).values(state=saved.model_dump(),updated_ms=now())).rowcount
            if not changed:raise HTTPException(409,'学习流程执行已过时，请刷新后继续。')
            if flow.lastAssessment:
                check_id=flow.lastAssessment.checkId
                row=db.execute(sa.select(t.agent_checks.c.result).where(t.agent_checks.c.id==check_id,
                    t.agent_checks.c.learner_id==self.learner,t.agent_checks.c.conversation_id==sid).with_for_update()).scalar_one_or_none()
                if row and row.get('_evaluation'):
                    snapshot={'revision':saved.revision,'phase':saved.phase,'current':saved.current,
                        'steps':[{'id':step.id,'status':step.status} for step in saved.steps],
                        'returnToOriginal':bool(saved.returnTo),'assessmentStatus':flow.lastAssessment.status}
                    audit={**row['_evaluation']}
                    audit.setdefault('firstCommittedTransition',snapshot)
                    audit['latestCommittedCheckpoint']=snapshot
                    db.execute(t.agent_checks.update().where(t.agent_checks.c.id==check_id,
                        t.agent_checks.c.learner_id==self.learner).values(result={**row,'_evaluation':audit}))
                    annotate(evaluationCheckId=check_id,evaluationAuditLocation='agent_checks.result._evaluation')

        return saved

    def release(self,sid,token):
        with self.engine.begin() as db:
            db.execute(t.learning_flows.update().where(t.learning_flows.c.conversation_id==sid,
                t.learning_flows.c.learner_id==self.learner,t.learning_flows.c.lease_token==token).values(lease_token=None,lease_until_ms=None))

    def archived_curriculum(self,sid):
        from backend.agent_contracts import Curriculum
        from pydantic import ValidationError
        with self.engine.connect() as db:
            # Resume only a prior server-validated planner result, never a browser-supplied curriculum.
            result=db.execute(sa.select(t.agent_runs.c.result).where(t.agent_runs.c.conversation_id==sid,
                t.agent_runs.c.learner_id==self.learner,t.agent_runs.c.role=='planner',
                t.agent_runs.c.status=='succeeded').order_by(t.agent_runs.c.created_ms.desc()).limit(1)).scalar_one_or_none()
        try:return Curriculum.model_validate((result or {}).get('curriculum'))
        except ValidationError:return None

    def has_learning_task(self,sid):
        with self.engine.connect() as db:
            record=db.execute(sa.select(t.tasks.c.kind,t.tasks.c.extra).where(
                t.tasks.c.conversation_id==sid,t.tasks.c.learner_id==self.learner)).mappings().first()
        return bool(record and record['kind']=='learning' and record['extra'].get('present'))
