"""Private assessment audit lives with the owned check; traces contain references only."""
import hashlib
import time
import uuid
from backend.agent_trace import current_trace, error_info
from backend.agent_definitions import ASSESSOR_PROMPT

def evaluation_audit(raw, final, model, hinted, threshold, error=None):
    changes=[]
    if raw and final:
        for before,after in zip(raw['items'],final['items']):
            if before!=after:changes.append({'field':f"items[{before['index']}]",'before':before,'after':after})
        if raw.get('prerequisiteGap')!=final.get('prerequisiteGap'):
            changes.append({'field':'prerequisiteGap','before':raw.get('prerequisiteGap'),'after':final.get('prerequisiteGap')})
    coverage=sum(item['met'] for item in raw['items'])/len(raw['items']) if raw else None
    derived={'coverage':coverage,'contentStatus':('passed' if coverage>=threshold and not raw['criticalError'] else 'needs-review')} if raw and not error else None
    decisions=[]
    if hinted:decisions.append('hint_dependency_prevents_independent_mastery')
    if threshold==1:decisions.append('workflow_requires_every_criterion')
    if final and final['criticalError']:decisions.append('critical_error_prevents_mastery')
    if error:decisions.append('validation_rejected_no_transition')
    trace=current_trace.get()
    return {'version':1,'attemptId':uuid.uuid4().hex,'recordedAtMs':time.time_ns()//1000000,'rawJudgment':raw,'validatedAssessment':final,'changes':changes,
        'rawDerivedContentConclusion':derived,'policyDecisions':decisions,
        'validationStatus':'rejected' if error else 'accepted','error':error_info(error) if error else None,
        'hinted':bool(hinted),'threshold':threshold,'model':model,
        'promptVersion':'learning-memory-v5','promptSha256':hashlib.sha256(ASSESSOR_PROMPT.encode()).hexdigest(),
        'traceId':trace.id if trace else None,
        'rawMeaning':'Structured Evaluation before backend validation; not provider wire text or hidden reasoning'}
