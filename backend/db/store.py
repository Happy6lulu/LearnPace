"""Relational archive adapter. Only this transaction commits authoritative state.
The browser's existing calculations are proposals during this migration stage.
"""
import hashlib
import json
import time
from fastapi import HTTPException
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import insert as mysql_insert
from . import DEFAULT_LEARNER
from . import schema as t
from .contracts import SaveRequest


def key(*parts): return hashlib.sha256('|'.join(map(str, parts)).encode()).hexdigest()
def extra(value, known): return {k:v for k,v in value.items() if k not in known}
def now_ms(): return int(time.time()*1000)
def rows(db, table, *where): return list(db.execute(sa.select(table).where(*where)).mappings())
def put(db, table, values):
    exists = db.execute(sa.select(table.c.id).where(table.c.id==values['id'])).first()
    if exists: db.execute(table.update().where(table.c.id==values['id']).values(**values))
    else: db.execute(table.insert().values(**values))


class ArchiveStore:
    def __init__(self, engine, learner=DEFAULT_LEARNER):
        self.engine, self.learner = engine, learner

    def ensure_learner(self, db):
        statement = mysql_insert(t.learners).values(id=self.learner,name='默认开发学习者',revision=0,current_session_id=None,updated_ms=now_ms())
        db.execute(statement.on_duplicate_key_update(id=statement.inserted.id))

    def read(self):
        with self.engine.begin() as db:
            self.ensure_learner(db)
            learner = db.execute(sa.select(t.learners).where(t.learners.c.id==self.learner).with_for_update()).mappings().one()
            return {'revision':learner['revision'],'notebook':self._read(db,learner['current_session_id'])}

    def _read(self, db, current_id):
        cs = rows(db,t.conversations,t.conversations.c.learner_id==self.learner)
        if not cs: return None
        histories=[]; observations=[]
        for h in rows(db,t.completions,t.completions.c.learner_id==self.learner):
            histories.append({**h['extra'],'id':h['local_id'],'sessionId':h['original_session_id'],'title':h['extra'].get('title',''),
                'seconds':h['seconds'],'baseline':{'low':h['baseline_low'],'high':h['baseline_high']},'personalized':{'low':h['personal_low'],'high':h['personal_high']},
                'learnerId':self.learner,'calibrationEligible':h['calibration_eligible'],'at':h['at_ms'],'passed':h['passed'],'disputed':h['disputed'], 'timeValid':h['extra'].get('originalTimeValid',h['time_valid'])})
        for e in rows(db,t.evidence,t.evidence.c.learner_id==self.learner):
            observations.append({**e['extra'],'id':e['local_id'],'sessionId':e['original_session_id'],'kind':e['kind'],'strength':e['strength'],'text':e['text'],'at':e['at_ms'],'disputed':e['disputed']})
        histories.sort(key=lambda h:(h['at'],h['id'])); observations.sort(key=lambda e:(e['at'],e['id']))
        result=[]
        for c in sorted(cs,key=lambda c:(c['archive_order'],c['id'])):
            sid=c['id']; task=rows(db,t.tasks,t.tasks.c.conversation_id==sid)[0]
            topic_rows=sorted(rows(db,t.topics,t.topics.c.task_id==sid,t.topics.c.ordinal>=0),key=lambda r:r['ordinal'])
            topics=[{**r['extra'],'id':r['local_id'],'title':r['title'],'source':r['source'],'status':r['status'],'seconds':r['seconds'],'base':r['base_minutes'],'hints':r['hints'],'skipped':r['skipped']} for r in topic_rows]
            messages=[{**m['extra'],'id':m['local_id'],'role':m['role'],'text':m['text'],'at':m['at_ms']} for m in sorted(rows(db,t.messages,t.messages.c.conversation_id==sid),key=lambda m:m['ordinal'])]
            versions=[{**v['extra'],'id':v['local_id'],'at':v['at_ms'],'usedSeconds':v['used_seconds'],'remaining':{'low':v['low_minutes'],'high':v['high_minutes']},'reason':v['reason']} for v in sorted(rows(db,t.predictions,t.predictions.c.task_id==sid,t.predictions.c.ordinal>=0),key=lambda v:v['ordinal'])]
            material=rows(db,t.materials,t.materials.c.conversation_id==sid)
            s={**c['extra'],'schema':2,'id':sid,'title':c['title'],'createdAt':c['created_ms'],'source':material[0]['content'] if material else '',
                'isSample':c['is_sample'],'currentTopic':c['current_topic'],'seconds':c['seconds'],'active':False,'timerStarted':c['timer_started'],'timerUpdatedAt':None,
                'pendingCheck':c['pending_check'],'topics':topics,'messages':messages,'estimateVersions':versions,'profile':{'evidence':observations},'history':histories,
                'baseline':{'low':task['baseline_low'],'high':task['baseline_high']},'personalized':{'low':task['personal_low'],'high':task['personal_high']},
                'corrections':[{'at':r['at_ms'],'before':r['before_seconds'],'after':r['after_seconds']} for r in sorted(rows(db,t.corrections,t.corrections.c.task_id==sid),key=lambda r:r['ordinal'])]}
            if task['extra'].get('present'):
                s['task']={**task['extra']['fields'],'title':task['extra']['title'],'goal':task['goal'],'kind':task['kind'],'totalUnits':task['total_units'],'maxNumber':task['max_number'],'initialLow':task['extra']['initialLow'],'initialHigh':task['extra']['initialHigh']}
            progress=rows(db,t.practice,t.practice.c.task_id==sid)
            if progress:
                p=progress[0]
                qs=sorted(rows(db,t.questions,t.questions.c.task_id==sid),key=lambda q:q['ordinal'])
                question=lambda q:{'id':q['local_id'],'expression':q['expression'],'answer':q['answer'],'correction':q['correction']}
                s['practice']={'completed':p['completed'],'correct':p['correct'],'firstCorrect':p['first_correct'],'lastSeconds':p['last_seconds'],'measuredSeconds':p['measured_seconds'],'timingAdjusted':p['timing_adjusted'],
                    'pending':[question(q) for q in qs if q['bucket']=='pending'],'mistakes':[question(q) for q in qs if q['bucket']=='mistakes'],
                    'records':[{'messageId':r['original_message_id'],'count':r['count'],'correct':r['correct'],'seconds':r['seconds']} for r in sorted(rows(db,t.attempts,t.attempts.c.task_id==sid),key=lambda r:r['ordinal'])]}
            github=s.get('github')
            if github:
                github['files']=[{**f['extra'],'repo':f['repo'],'path':f['path'],'url':f['url'],'content':f['content'],'truncated':f['truncated']} for f in sorted(rows(db,t.sources,t.sources.c.conversation_id==sid),key=lambda f:f['ordinal'])]
            flow=db.execute(sa.select(t.learning_flows.c.state).where(t.learning_flows.c.conversation_id==sid,t.learning_flows.c.learner_id==self.learner)).scalar_one_or_none()
            if flow:
                from backend.workflow_contracts import LearningFlow,project_flow
                project_flow(s,LearningFlow.model_validate(flow))
            forecast=db.execute(sa.select(t.duration_forecasts.c.result).where(t.duration_forecasts.c.conversation_id==sid,t.duration_forecasts.c.learner_id==self.learner).order_by(t.duration_forecasts.c.created_ms.desc()).limit(1)).scalar_one_or_none()
            if forecast:s['durationForecast']=forecast
            result.append(s)
        current=next((s for s in result if s['id']==current_id),result[-1])
        return {'version':2,'current':current,'archive':[s for s in result if s['id']!=current['id']]}

    def save(self, body: SaveRequest):
        digest=key(json.dumps(body.model_dump(),ensure_ascii=False,sort_keys=True,allow_nan=False))
        opid=key(self.learner,body.operationId)
        with self.engine.begin() as db:
            self.ensure_learner(db)
            owner=db.execute(sa.select(t.learners).where(t.learners.c.id==self.learner).with_for_update()).mappings().one()
            old=rows(db,t.operations,t.operations.c.id==opid)
            if old:
                if old[0]['request_hash']!=digest: raise HTTPException(409,'幂等 ID 已用于不同内容。')
                return old[0]['result']
            if body.revision!=owner['revision']: raise HTTPException(409,'档案版本已变化；本机待提交数据已保留，请刷新读取数据库版本。')
            existing={c['id'] for c in rows(db,t.conversations,t.conversations.c.learner_id==self.learner)}
            incoming=[*body.notebook['archive'],body.notebook['current']]
            if body.mode=='commit' and not existing.issubset({s['id'] for s in incoming}): raise HTTPException(422,'提交不能删除已有对话。')
            selected=[s for s in incoming if body.mode!='import' or s['id'] not in existing]
            for order,s in enumerate(selected): self._session(db,s,order,opid,body.mode=='import',s['id']==body.notebook['current']['id'])
            # Shared observations and history are deduplicated; the current snapshot is newest.
            shared_seen={'evidence':{},'history':{}}
            for s in selected: self._shared(db,s,body.mode=='import',shared_seen)
            for s in selected: self._bases(db,s)
            revision=owner['revision']+1
            current=owner['current_session_id'] if body.mode=='import' and owner['current_session_id'] else body.notebook['current']['id']
            db.execute(t.learners.update().where(t.learners.c.id==self.learner).values(revision=revision,current_session_id=current,updated_ms=now_ms()))
            result={'revision':revision,'added':len({s['id'] for s in selected}-existing),'sessions':len(existing|{s['id'] for s in selected})}
            db.execute(t.operations.insert().values(id=opid,learner_id=self.learner,request_hash=digest,revision=revision,kind=body.mode,result=result,created_ms=now_ms()))
            return result

    def _session(self,db,s,order,opid,importing,current):
        sid=s['id']
        if s.get('learnerId') not in (None,self.learner): raise HTTPException(403,'客户端不能更改学习者归属。')
        collision=rows(db,t.conversations,t.conversations.c.id==sid)
        if collision and collision[0]['learner_id']!=self.learner: raise HTTPException(403,'资源不属于当前开发学习者。')
        plan=s.get('task') or {}; old=rows(db,t.tasks,t.tasks.c.id==sid)
        if old and old[0]['extra'].get('present') and (old[0]['baseline_low']!=s['baseline']['low'] or old[0]['baseline_high']!=s['baseline']['high'] or old[0]['personal_low']!=s['personalized']['low'] or old[0]['personal_high']!=s['personalized']['high']): raise HTTPException(409,'初始预测不能被覆盖。')
        known={'schema','id','createdAt','title','source','isSample','topics','currentTopic','profile','messages','baseline','personalized','estimateVersions','history','active','seconds','timerStarted','timerUpdatedAt','pendingCheck','corrections','task','practice','github','learningFlow','durationForecast'}
        extras=extra(s,known)
        if s.get('github'): extras['github']=extra(s['github'],{'files'})
        put(db,t.conversations,dict(id=sid,learner_id=self.learner,title=s['title'],created_ms=s['createdAt'],updated_ms=now_ms() if current or not collision else collision[0]['updated_ms'],archive_order=order,current_topic=s['currentTopic'],seconds=s['seconds'],timer_started=bool(s.get('timerStarted')),is_sample=s['isSample'],pending_check=s['pendingCheck'],extra=extras))
        put(db,t.tasks,dict(id=sid,conversation_id=sid,learner_id=self.learner,kind=plan.get('kind','learning'),goal=plan.get('goal',s['title']),total_units=plan.get('totalUnits'),max_number=plan.get('maxNumber'),baseline_low=s['baseline']['low'],baseline_high=s['baseline']['high'],personal_low=s['personalized']['low'],personal_high=s['personalized']['high'],timing_basis='arithmetic-answer-v1' if plan.get('kind')=='arithmetic' else 'session-elapsed-v1',specification=plan.get('taskSpec'),extra={'present':bool(plan),'title':plan.get('title'),'initialLow':plan.get('initialLow'),'initialHigh':plan.get('initialHigh'),'fields':extra(plan,{'title','goal','kind','totalUnits','maxNumber','initialLow','initialHigh'})}))
        prior_material=rows(db,t.materials,t.materials.c.conversation_id==sid)
        if prior_material and prior_material[0]['content']!=s['source']:
            from backend.semantic_vectors import invalidate
            invalidate(db,self.learner,'session-source',sid)
        if s['source']: put(db,t.materials,dict(id=sid,conversation_id=sid,title=s['title'],content=s['source']))
        db.execute(t.topics.update().where(t.topics.c.task_id==sid,t.topics.c.ordinal<0).values(ordinal=t.topics.c.ordinal-10000))
        db.execute(t.topics.update().where(t.topics.c.task_id==sid,t.topics.c.ordinal>=0).values(ordinal=-t.topics.c.ordinal-1))
        for i,topic in enumerate(s['topics']):
            tid=key(sid,topic['id'])
            put(db,t.topics,dict(id=tid,task_id=sid,local_id=topic['id'],ordinal=i,title=topic['title'],source=topic['source'],status=topic['status'],seconds=topic['seconds'],base_minutes=topic['base'],hints=topic['hints'],skipped=topic['skipped'],extra=extra(topic,{'id','title','source','status','seconds','base','hints','skipped'})))
            if s['source']: put(db,t.chunks,dict(id=tid,material_id=sid,topic_id=tid,ordinal=i,content=topic['source']))
        old_messages=rows(db,t.messages,t.messages.c.conversation_id==sid)
        if len(s['messages'])<len(old_messages): raise HTTPException(409,'已有消息不能删除。')
        for i,m in enumerate(s['messages']):
            mid=key(sid,m['id']); prior=next((x for x in old_messages if x['id']==mid),None)
            if prior and (prior['ordinal']!=i or prior['text']!=m['text'] or prior['role']!=m['role']): raise HTTPException(409,'已有消息不能被改写或重排。')
            localtopic=next((x for x in s['topics'] if x['id']==m.get('topicId')),None)
            put(db,t.messages,dict(id=mid,conversation_id=sid,task_id=sid,topic_id=key(sid,localtopic['id']) if localtopic else None,local_id=m['id'],ordinal=i,role=m['role'],text=m['text'],at_ms=m['at'],extra=extra(m,{'id','role','text','at'})))
        if old and not old[0]['extra'].get('present') and plan:
            db.execute(t.predictions.update().where(t.predictions.c.task_id==sid,t.predictions.c.ordinal>=0).values(ordinal=-t.predictions.c.ordinal-10000))
        for i,v in enumerate(s['estimateVersions']):
            vid=key(sid,v['id']); prior=rows(db,t.predictions,t.predictions.c.id==vid)
            if prior and (prior[0]['low_minutes']!=v['remaining']['low'] or prior[0]['high_minutes']!=v['remaining']['high'] or prior[0]['at_ms']!=v['at'] or prior[0]['reason']!=v['reason'] or prior[0]['used_seconds']!=v['usedSeconds'] or prior[0]['extra']!=extra(v,{'id','at','usedSeconds','remaining','reason'})): raise HTTPException(409,'已有预测版本不能覆盖。')
            put(db,t.predictions,dict(id=vid,task_id=sid,local_id=v['id'],ordinal=i,at_ms=v['at'],used_seconds=v['usedSeconds'],low_minutes=v['remaining']['low'],high_minutes=v['remaining']['high'],reason=v['reason'],algorithm_version=v.get('algorithmVersion','legacy-unversioned'),extra=extra(v,{'id','at','usedSeconds','remaining','reason'})))
        for i,c in enumerate(s['corrections']):
            cid=key(sid,'correction',i); prior=rows(db,t.corrections,t.corrections.c.id==cid)
            if prior and (prior[0]['at_ms']!=c['at'] or prior[0]['before_seconds']!=c['before'] or prior[0]['after_seconds']!=c['after']): raise HTTPException(409,'既有耗时修正不能改写。')
            put(db,t.corrections,dict(id=cid,task_id=sid,ordinal=i,at_ms=c['at'],before_seconds=c['before'],after_seconds=c['after']))
        db.execute(t.sources.delete().where(t.sources.c.conversation_id==sid))
        for i,f in enumerate((s.get('github') or {}).get('files',[])):
            put(db,t.sources,dict(id=key(sid,'github',i),conversation_id=sid,ordinal=i,repo=f['repo'],path=f['path'],url=f['url'],content=f['content'],truncated=f['truncated'],extra=extra(f,{'repo','path','url','content','truncated'})))
        # One checkpoint per batch, not per display tick. Recovery always pauses uncertain time.
        db.execute(t.timer_events.insert().values(id=key(sid,opid),task_id=sid,operation_id=opid,kind='legacy-import' if importing else 'running-checkpoint' if s['active'] else 'paused-checkpoint',observed_ms=now_ms(),total_seconds=s['seconds']))
        if s.get('practice'): self._practice(db,sid,s['practice'])
        version_id=s.get('materialVersionId')
        if version_id:
            version=rows(db,t.versions,t.versions.c.id==version_id,t.versions.c.learner_id==self.learner)
            if not version or not version[0]['ready_ms'] or version[0]['text']!=s['source']:
                raise HTTPException(422,'资料版本不可用或原文不匹配。')
            prior=rows(db,t.material_uses,t.material_uses.c.conversation_id==sid)
            if prior and prior[0]['version_id']!=version_id:raise HTTPException(409,'学习会话的原资料版本不能替换。')
            put(db,t.material_uses,dict(id=key(sid,version_id),version_id=version_id,conversation_id=sid))


    def _practice(self,db,sid,p):
        put(db,t.practice,dict(id=sid,task_id=sid,completed=p['completed'],correct=p['correct'],first_correct=p['firstCorrect'],last_seconds=p['lastSeconds'],measured_seconds=p['measuredSeconds'],timing_adjusted=bool(p.get('timingAdjusted'))))
        db.execute(t.questions.delete().where(t.questions.c.task_id==sid))
        for bucket in ('pending','mistakes'):
            for i,q in enumerate(p[bucket]): db.execute(t.questions.insert().values(id=key(sid,bucket,q['id']),task_id=sid,local_id=q['id'],bucket=bucket,ordinal=i,expression=q['expression'],answer=q['answer'],correction=q['correction']))
        db.execute(t.attempts.delete().where(t.attempts.c.task_id==sid))
        for i,r in enumerate(p['records']):
            mid=key(sid,r['messageId']); exists=rows(db,t.messages,t.messages.c.id==mid)
            put(db,t.attempts,dict(id=key(sid,'attempt',i),task_id=sid,message_id=mid if exists else None,ordinal=i,original_message_id=r['messageId'],count=r['count'],correct=r['correct'],seconds=r['seconds']))

    def _shared(self,db,s,importing,seen=None):
        # Every notebook session carries shared history/profile. Process equal
        # copies once per transaction, preserving ordered changes to the same ID.
        seen=seen if seen is not None else {'evidence':{},'history':{}}
        if not importing:
            from backend.learning_records import finalize_completed_timing
            finalize_completed_timing(db,self.learner,s)
        if s.get('corrections'):
            db.execute(t.learning_records.update().where(t.learning_records.c.learner_id==self.learner,
                t.learning_records.c.conversation_id==s['id']).values(timing_valid=False,eligible=False))
        for e in s['profile']['evidence']:
            signature=json.dumps(e,ensure_ascii=False,sort_keys=True,allow_nan=False)
            if seen['evidence'].get(e['id'])==signature:continue
            seen['evidence'][e['id']]=signature
            eid=key(self.learner,e['id'])
            if importing and rows(db,t.evidence,t.evidence.c.id==eid): continue
            owner=rows(db,t.conversations,t.conversations.c.id==e['sessionId'],t.conversations.c.learner_id==self.learner)
            tid=key(e['sessionId'],e['topicId']); mid=key(e['sessionId'],e['messageId'])
            topic=rows(db,t.topics,t.topics.c.id==tid) if owner else []; message=rows(db,t.messages,t.messages.c.id==mid) if owner else []
            if owner and (not topic or not message): raise HTTPException(422,'学习证据与知识点或消息的关联无效。')
            if e['disputed'] and e['kind'] in ('mastery','misconception'):
                db.execute(t.learning_records.update().where(t.learning_records.c.learner_id==self.learner,
                    t.learning_records.c.conversation_id==e['sessionId']).values(disputed=True,eligible=False))
            put(db,t.evidence,dict(id=eid,learner_id=self.learner,task_id=e['sessionId'] if owner else None,topic_id=tid if topic else None,message_id=mid if message else None,local_id=e['id'],original_session_id=e['sessionId'],kind=e['kind'],strength=e['strength'],text=e['text'],at_ms=e['at'],disputed=e['disputed'],extra=extra(e,{'id','sessionId','kind','strength','text','at','disputed'})))
        for h in s['history']:
            # New whole-task clocks must be validated against their source session,
            # not another session carrying a copy of shared history.
            if h.get('algorithmVersion')=='foreground-including-wait-v2' and h['sessionId']!=s['id']:continue
            signature=json.dumps(h,ensure_ascii=False,sort_keys=True,allow_nan=False)
            if seen['history'].get(h['id'])==signature:continue
            seen['history'][h['id']]=signature
            hid=key(self.learner,h['id'])
            if importing and rows(db,t.completions,t.completions.c.id==hid): continue
            owner=rows(db,t.tasks,t.tasks.c.id==h['sessionId'],t.tasks.c.learner_id==self.learner)
            topic=rows(db,t.topics,t.topics.c.id==key(h['sessionId'],h['topicId'])) if owner else []
            # Legacy fields are preserved but never upgraded into reliable samples.
            prior=rows(db,t.completions,t.completions.c.id==hid)
            legacy_imported=importing or bool(prior and prior[0]['extra'].get('legacyImported'))
            spec=h.get('taskSpec') or {}
            complete_spec=all(spec.get(k) for k in ('type','domain','difficulty','completionStandard','timingBasis','foundation')) and isinstance(h.get('predictedAt'),(int,float)) and h['predictedAt']<h['at']
            eligible=bool(complete_spec and not legacy_imported and owner and topic and h.get('learnerId')==self.learner and h.get('independent') is True and h.get('timingKind')=='measured' and h.get('taskSpec') and h.get('algorithmVersion') and h.get('timeValid') is True and h['passed'] and not h['disputed'] and h['seconds']>0)
            progress=rows(db,t.practice,t.practice.c.task_id==h['sessionId']) if owner else []
            outstanding=rows(db,t.questions,t.questions.c.task_id==h['sessionId']) if owner else []
            p=progress[0] if progress else {}; plan=owner[0] if owner else {}
            timed=h.get('timedAttempts'); total=h.get('totalAttempts')
            arithmetic_valid=bool(not legacy_imported and owner and topic and plan.get('kind')=='arithmetic' and p.get('correct')==plan.get('total_units') and not outstanding and h.get('signature') and timed and timed==total and h.get('timeValid') is True and h['passed'] and not h['disputed'] and h['seconds']>0 and abs(h['seconds']-p.get('measured_seconds',-1))<.01)
            from backend.duration_contracts import TIMING_BASIS
            if h.get('algorithmVersion')==TIMING_BASIS:
                from backend.learning_records import timing_snapshot
                from types import SimpleNamespace
                measurement=timing_snapshot(SimpleNamespace(context={'timing':{
                    'usedSeconds':s['seconds'],'study':s.get('studyTiming')}}))
                arithmetic_valid=bool(not legacy_imported and owner and topic and plan.get('kind')=='arithmetic'
                    and p.get('correct')==plan.get('total_units') and not outstanding and h.get('signature')
                    and h.get('timeValid') is True and h['passed'] and not h['disputed'] and not s['active']
                    and measurement['valid'] and h['seconds']>0 and abs(h['seconds']-measurement['effective'])<.01)
            eligible=eligible or arithmetic_valid
            timing_basis=(TIMING_BASIS if h.get('algorithmVersion')==TIMING_BASIS else 'arithmetic-answer-v1') if arithmetic_valid else (h.get('taskSpec') or {}).get('timingBasis','legacy-unconfirmed')
            if prior and (prior[0]['signature']!=h.get('signature') or (prior[0]['extra'] or {}).get('title')!=h.get('title')):
                from backend.semantic_vectors import invalidate
                invalidate(db,self.learner,'arithmetic',hid)
            put(db,t.completions,dict(id=hid,learner_id=self.learner,task_id=h['sessionId'] if owner else None,topic_id=topic[0]['id'] if topic else None,local_id=h['id'],original_session_id=h['sessionId'],kind=owner[0]['kind'] if owner else 'unknown',signature=h.get('signature'),at_ms=h['at'],seconds=h['seconds'],passed=h['passed'],disputed=h['disputed'],time_valid=h.get('timeValid') is True,calibration_eligible=eligible,timing_basis=timing_basis,baseline_low=h['baseline']['low'],baseline_high=h['baseline']['high'],personal_low=h['personalized']['low'],personal_high=h['personalized']['high'],extra={**extra(h,{'id','sessionId','seconds','baseline','personalized','at','passed','disputed','timeValid','signature'}),'signature':h.get('signature'),'originalTimeValid':h.get('timeValid'),'legacyImported':legacy_imported}))

    def _bases(self,db,s):
        for v in s['estimateVersions']:
            for local_id in s.get('calibrationIds',[]):
                h=rows(db,t.completions,t.completions.c.id==key(self.learner,local_id),t.completions.c.at_ms<v['at'],t.completions.c.calibration_eligible==True)
                if h: put(db,t.prediction_basis,dict(id=key(s['id'],v['id'],local_id),prediction_id=key(s['id'],v['id']),completion_id=h[0]['id']))

    def list_conversations(self,offset,limit):
        with self.engine.connect() as db:
            query=sa.select(t.conversations.c.id,t.conversations.c.title,t.conversations.c.updated_ms).where(t.conversations.c.learner_id==self.learner).order_by(t.conversations.c.updated_ms.desc(),t.conversations.c.id).offset(offset).limit(limit)
            return [dict(r) for r in db.execute(query).mappings()]

    def message_page(self,sid,after,limit):
        with self.engine.connect() as db:
            if not rows(db,t.conversations,t.conversations.c.id==sid,t.conversations.c.learner_id==self.learner): raise HTTPException(404,'对话不存在。')
            query=sa.select(t.messages).where(t.messages.c.conversation_id==sid,t.messages.c.ordinal>after).order_by(t.messages.c.ordinal).limit(limit)
            return [{'id':r['local_id'],'ordinal':r['ordinal'],'role':r['role'],'text':r['text'],'at':r['at_ms']} for r in db.execute(query).mappings()]

    def qualified_history(self,kind,before,limit,signature=None,timing_basis=None):
        with self.engine.connect() as db:
            query=sa.select(t.completions).where(t.completions.c.learner_id==self.learner,t.completions.c.kind==kind,t.completions.c.calibration_eligible==True,t.completions.c.at_ms<before).order_by(t.completions.c.at_ms.desc(),t.completions.c.id).limit(limit)
            if signature is not None: query=query.where(t.completions.c.signature==signature)
            if timing_basis is not None: query=query.where(t.completions.c.timing_basis==timing_basis)
            return [{'id':r['local_id'],'at':r['at_ms'],'seconds':r['seconds'],'signature':r['signature'],'timingBasis':r['timing_basis']} for r in db.execute(query).mappings()]
