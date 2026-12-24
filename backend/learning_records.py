"""Idempotent assessment records. Unknown timing stays NULL, never inferred from wall time."""
from backend.agent_trace import traced,annotate
import math
import sqlalchemy as sa
from backend.agent_store import now
from backend.db import schema as t
from backend.db.store import key
from backend.duration_contracts import TIMING_BASIS


def number(value):
    return float(value) if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) and value>=0 else None


def timing_snapshot(body):
    timing=body.context.get('timing') or {};study=timing.get('study') or {}
    elapsed=number(timing.get('usedSeconds'))
    effective=number(study.get('effectiveSeconds')) if study.get('basis')==TIMING_BASIS else None
    parts=[number(study.get(field)) for field in ('effectiveSeconds','hiddenSeconds','unclassifiedSeconds')]
    waiting=number(study.get('waitingSeconds'))
    classified=(all(part is not None for part in parts) and elapsed is not None and abs(sum(parts)-elapsed)<=1
                and parts[2]==0 and waiting is not None and effective is not None and waiting<=effective)
    return {'elapsed':elapsed,'effective':effective,'valid':effective is not None and elapsed is not None and effective<=elapsed and classified and study.get('uncertain') is not True}


def accumulate(flow,body):
    current=timing_snapshot(body);start=flow.timingStart or {}
    step=flow.steps[flow.current]
    previous=flow.timingTotals.get(step.id,{'elapsed':0.,'effective':0.,'valid':True})
    valid=bool(previous['valid'] and current['valid'] and start.get('valid') and current['effective']>=start['effective'] and current['elapsed']>=start['elapsed'])
    if valid:
        previous={'elapsed':previous['elapsed']+current['elapsed']-start['elapsed'],
            'effective':previous['effective']+current['effective']-start['effective'],'valid':True}
    else:previous={'elapsed':None,'effective':None,'valid':False}
    flow.timingTotals[step.id]=previous
    flow.timingStart=current
    return current,previous


@traced('save.learning_record')
def save_record(store,sid,check_id,flow,step,assessment,snapshot,total):
    annotate(checkId=check_id)
    task=flow.durationForecast.task.model_dump() if flow.durationForecast else None
    full=flow.phase=='completed' and all(item.status=='passed' for item in flow.steps) and flow.returnTo is None
    if task:
        task['scope']='task' if full else 'assessment'
        task['remedial']=bool(step.attempts or flow.replans or any(item.attempts>1 for item in flow.steps))
    totals=list(flow.timingTotals.values()) if full else [total]
    valid=bool(totals and all(item['valid'] for item in totals))
    elapsed=sum(item['elapsed'] for item in totals) if valid else None
    effective=sum(item['effective'] for item in totals) if valid else None
    with store.engine.begin() as db:
        store.owner(db,sid)
        check=db.execute(sa.select(t.agent_checks).where(t.agent_checks.c.id==check_id,
            t.agent_checks.c.learner_id==store.learner,t.agent_checks.c.conversation_id==sid)).mappings().one()
        # Includes earlier checks and legacy checkpoints predating flow.assisted.
        assisted=flow.assisted or bool(db.execute(sa.select(t.agent_checks.c.id).where(
            t.agent_checks.c.learner_id==store.learner,t.agent_checks.c.conversation_id==sid,
            t.agent_checks.c.hinted==True).limit(1)).first())
        if task:task['assisted']=assisted
        eligible=bool(full and flow.timingScopeComplete and valid and effective and effective>0 and not assisted and task)
        if task and full:
            task.update(completionEligible=eligible,timingFinalized=False)
        identity=key(store.learner,check_id,'learning-record')
        if db.execute(sa.select(t.learning_records.c.id).where(t.learning_records.c.id==identity)).first():return
        db.execute(t.learning_records.insert().values(id=identity,learner_id=store.learner,conversation_id=sid,
            check_id=check_id,topic_id=step.id,goal=flow.returnTo.curriculum.goal if flow.returnTo else flow.curriculum.goal,
            topic=step.title,task_kind='learning',specification=task,difficulty=task.get('difficulty') if task else None,
            elapsed_seconds=snapshot['elapsed'],effective_seconds=snapshot['effective'],elapsed_duration=elapsed,
            effective_duration=effective,timing_basis=TIMING_BASIS if snapshot['effective'] is not None else None,
            timing_valid=valid,completed=assessment.status=='passed' and assessment.coverage==1,
            eligible=False,  # Final response waiting is measured by the browser, then confirmed below.
            disputed=False,answer='',assessment=assessment.model_dump()|{'evaluationCheckId':check_id},created_ms=now()))


def finalize_completed_timing(db,learner,session):
    """Confirm the stopped browser clock after the final reply, once per task.

    Eligibility remains server-owned. A client cannot complete an unfinished
    workflow, repair invalid timing or remove assisted/disputed flags here.
    """
    client_flow=session.get('learningFlow') or {}
    if session.get('active') or client_flow.get('phase')!='completed':return
    saved=db.execute(sa.select(t.learning_flows.c.state).where(
        t.learning_flows.c.learner_id==learner,t.learning_flows.c.conversation_id==session['id'])).scalar_one_or_none()
    if (not saved or saved.get('phase')!='completed' or not saved.get('timingScopeComplete')
            or client_flow.get('revision')!=saved.get('revision')
            or client_flow.get('lastRequest')!=saved.get('lastRequest')):return
    from types import SimpleNamespace
    snapshot=timing_snapshot(SimpleNamespace(context={'timing':{
        'usedSeconds':session['seconds'],'study':session.get('studyTiming')}}))
    records=db.execute(sa.select(t.learning_records).where(t.learning_records.c.learner_id==learner,
        t.learning_records.c.conversation_id==session['id'],t.learning_records.c.timing_basis==TIMING_BASIS)).mappings()
    for row in records:
        spec=row['specification'] or {}
        if spec.get('scope')!='task' or spec.get('timingFinalized'):continue
        valid=bool(snapshot['valid'] and row['timing_valid'] and snapshot['effective']>=row['effective_duration']
                   and snapshot['elapsed']>=row['elapsed_duration'])
        spec=spec|{'timingFinalized':True}
        db.execute(t.learning_records.update().where(t.learning_records.c.id==row['id']).values(
            specification=spec,effective_duration=snapshot['effective'] if valid else None,
            elapsed_duration=snapshot['elapsed'] if valid else None,timing_valid=valid,
            eligible=bool(valid and snapshot['effective']>0 and spec.get('completionEligible')
                          and not spec.get('assisted') and not row['disputed'])))
