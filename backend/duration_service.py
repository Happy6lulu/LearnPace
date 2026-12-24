"""Scoped hybrid history retrieval and auditable forecast storage."""
import sqlalchemy as sa
from backend.db import schema as t
from backend.db.store import key
from backend.agent_store import now
from backend.duration_contracts import DurationForecast,TIMING_BASIS
from backend.agent_trace import traced,annotate
from backend.duration_quality import comparable,select_history,POLICY_VERSION


class DurationService:
    def __init__(self,store):self.store=store

    def cached(self,sid,request_id):
        with self.store.engine.connect() as db:
            result=db.execute(sa.select(t.duration_forecasts.c.result).where(
                t.duration_forecasts.c.id==key(self.store.learner,sid,request_id,'duration'),
                t.duration_forecasts.c.learner_id==self.store.learner)).scalar_one_or_none()
        return DurationForecast.model_validate(result) if result else None

    @traced('duration.history')
    def retrieve(self,task,sid,before):
        """Retrieve five eligible samples using BM25 + Chroma weighted RRF."""
        from backend.hybrid_retrieval import search
        arithmetic=task.kind=='arithmetic'
        annotate(queryConditions={'learnerScoped':True,'kind':task.kind,'beforeMs':before,
                 'excludeCurrentSession':True,'completed':True,'disputed':False,'timingValid':True,
                 'eligible':True,'positiveDuration':True,'wholeTask':not arithmetic,
                 'qualityPolicy':POLICY_VERSION})
        table=t.completions if arithmetic else t.learning_records
        conditions=[table.c.learner_id==self.store.learner,table.c.timing_basis==TIMING_BASIS]
        if arithmetic:
            conditions += [table.c.original_session_id!=sid,table.c.kind=='arithmetic',table.c.calibration_eligible==True,
                table.c.disputed==False,table.c.time_valid==True,table.c.passed==True,table.c.at_ms<before,table.c.seconds>0]
        else:
            conditions += [table.c.conversation_id!=sid,table.c.disputed==False,table.c.timing_valid==True,
                table.c.completed==True,table.c.eligible==True,table.c.task_kind=='learning',
                table.c.created_ms<before,table.c.effective_duration>0,
                ~sa.exists(sa.select(t.agent_checks.c.id).where(
                    t.agent_checks.c.conversation_id==table.c.conversation_id,
                    t.agent_checks.c.learner_id==self.store.learner,t.agent_checks.c.hinted==True))]
        with self.store.engine.connect() as db:self.store.owner(db,sid)
        def batches():
            last=''
            while True:
                with self.store.engine.connect() as db:
                    rows=list(db.execute(sa.select(table).where(*conditions,table.c.id>last).order_by(table.c.id).limit(128)).mappings())
                if not rows:break
                last=rows[-1]['id'];batch=[]
                for row in rows:
                    if arithmetic:
                        spec=row['signature'] or ''
                        if not comparable(task, {'signature':spec}):continue
                        candidate={'id':row['local_id'],'content':str((row['extra'] or {}).get('title') or '口算练习')+' '+spec,
                            'actualSeconds':row['seconds'],'timingBasis':TIMING_BASIS,'mastery':'已完成并通过',
                            'completed':True,'recordedAt':row['at_ms'],'taskSpec':spec}
                    else:
                        spec=row['specification'] or {}
                        if spec.get('scope')!='task' or not comparable(task,spec):continue
                        candidate={'id':row['id'],'content':row['goal']+' '+row['topic'],'actualSeconds':row['effective_duration'],
                            'timingBasis':row['timing_basis'],'mastery':'已完成并通过','completed':True,'recordedAt':row['created_ms'],
                            'difficulty':row['difficulty'],'foundation':spec.get('foundation','unknown'),
                            'taskMetadata':{k:spec.get(k,'unknown') for k in ('domain','topic','difficulty','foundation')}}
                    batch.append((row['id'],candidate))
                if not batch:continue
                yield [(identity,item['content'],item) for identity,item in batch]
        hits=search(self.store.engine,self.store.learner,
            'arithmetic' if arithmetic else 'learning',batches(),' '.join((task.goal,task.domain,task.topic)),limit=40)
        ranked=select_history(hits,task,before,limit=40)
        result=ranked[:5]
        annotate(historyQuality=[{'id':item['id'],**item['quality']} for item in ranked])
        annotate(adoptedHistory=[{'id':item['id'],'actualSeconds':item['actualSeconds'],
                 'timingBasis':item['timingBasis']} for item in result])
        return result

    @traced('save.forecast')
    def save(self,sid,request_id,forecast):
        annotate(forecastId=key(self.store.learner,sid,request_id,'duration'),sampleIds=forecast.sampleIds)
        with self.store.engine.begin() as db:
            self.store.owner(db,sid)
            identity=key(self.store.learner,sid,request_id,'duration')
            if not db.execute(sa.select(t.duration_forecasts.c.id).where(t.duration_forecasts.c.id==identity)).first():
                db.execute(t.duration_forecasts.insert().values(id=identity,learner_id=self.store.learner,
                    conversation_id=sid,result=forecast.model_dump(),created_ms=now()))
