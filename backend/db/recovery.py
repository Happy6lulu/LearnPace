"""Recover unsaved work by importing isolated copies, never overwriting stored time."""
import copy
from .store import key

def recovery_notebook(book,learner,remote=None):
    existing={s['id']:s for s in ([remote['current'],*remote['archive']] if remote else [])}
    recovered=copy.deepcopy(book)
    for session in [recovered['current'],*recovered['archive']]:
        original=session['id']
        prior=existing.get(original)
        fields=('messages','seconds','source','task','practice','corrections','estimateVersions')
        if prior and all(session.get(k)==prior.get(k) for k in fields):continue
        sid=key(learner,'recovery',original,session['messages'],session['seconds'])
        session['id']=sid;session['title']='恢复记录 · '+session['title'];session['active']=False
        session.pop('learningFlow',None)
        session.pop('durationForecast',None)
        # Server rubrics belong to their original conversation, never a copy.
        if isinstance(session.get('pendingCheck'),dict) and session['pendingCheck'].get('id'):
            session['pendingCheck']=None
        session['recoveredFrom']=original
        session['timerUpdatedAt']=None
        own_e=[e for e in session['profile']['evidence'] if e['sessionId']==original]
        own_h=[h for h in session['history'] if h['sessionId']==original]
        ids={e['id']:key(sid,e['id']) for e in own_e}
        for e in own_e:e['id']=ids[e['id']];e['sessionId']=sid
        for h in own_h:
            h['id']=key(sid,h['id']);h['sessionId']=sid;h['timeValid']=False;h['calibrationEligible']=False
            h['evidenceIds']=[ids.get(i,i) for i in h['evidenceIds']]
        for item in [*session['messages'],*session['topics'],*session['estimateVersions']]:
            if 'evidenceIds' in item:item['evidenceIds']=[ids.get(i,i) for i in item['evidenceIds']]
        session['profile']['evidence']=own_e;session['history']=own_h
    return recovered
