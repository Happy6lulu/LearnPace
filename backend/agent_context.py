"""Role-specific model inputs. Routing/persistence identifiers never reach workers."""
def task_summary(context):
    task=context.get('task') or {}
    return {k:task[k] for k in ('title','goal','kind','totalUnits','maxNumber','operations','initialLow','initialHigh') if k in task}

def profile(context):
    return {'evidence':[{k:e[k] for k in ('kind','strength','text') if k in e} for e in context.get('profile',{}).get('evidence',[])[:8]]}

def memories(context):
    return [{k:r[k] for k in ('title','goal','excerpts','evidence') if k in r} for r in context.get('learningReferences',[])[:3]]


def forecast_context(value):
    return {k:value[k] for k in ('low','high','sampleCount','basis','timingBasis','reason') if k in value}

def commander_input(body,has_check):
    return {'question':body.messages[-1].content,'task':task_summary(body.context),'topic':{k:v for k,v in body.context.get('topic',{}).items() if k in ('title','status')},'hasSavedCheck':has_check,
            'savedCheckId':(body.context.get('pendingCheck') or {}).get('id') if has_check else None}

def planner_input(body):
    result={'request':body.messages[-1].content,'task':task_summary(body.context),'curriculum':body.context.get('curriculum'),'previousLearning':memories(body.context),'profile':profile(body.context),'source':body.source,'ragStatus':body.context.get('ragStatus')}
    if body.context.get('learningFlow'):result['learningFlow']=body.context['learningFlow']
    if body.context.get('durationForecast'):result['durationForecast']=forecast_context(body.context['durationForecast'])
    if body.context.get('learningSummary'):result['learningSummary']=body.context['learningSummary']
    result['historyIsPartial']=bool((body.context.get('contextInfo') or {}).get('omittedUncovered'))
    return result

def teacher_input(body):
    context=body.context
    keep={k:context[k] for k in ('github','curriculum','learningFlow','learningSummary','ragStatus','research') if k in context}
    if context.get('durationForecast'):keep['durationForecast']=forecast_context(context['durationForecast'])
    practice=context.get('practice')
    if isinstance(practice,dict):keep['practice']={k:practice[k] for k in ('completed','firstCorrect','mistakes') if k in practice}
    timing=context.get('timing')
    if isinstance(timing,dict):
        keep['timing']={k:timing[k] for k in ('usedSeconds','latest') if k in timing}
        if isinstance(timing.get('study'),dict):keep['timing']['study']={k:v for k,v in timing['study'].items() if k in ('basis','effectiveSeconds','waitingSeconds','hiddenSeconds','unclassifiedSeconds','uncertain')}
    keep['task']=task_summary(context) or None
    keep['topic']={k:v for k,v in context.get('topic',{}).items() if k in ('title','status','base')}
    keep['profile']=profile(context);keep['learningReferences']=memories(context)
    pending=context.get('pendingCheck') or {}
    keep['pendingCheck']={k:pending[k] for k in ('question','hinted') if k in pending} or None
    info=context.get('contextInfo') or {}
    if info:keep['historyIsPartial']=bool(info.get('omittedUncovered'))
    messages=[];budget=info.get('budgetChars',12000)
    for index,message in enumerate(reversed(body.messages[-info.get('recentLimit',8):])):
        content=message.content[:min(12000 if index==0 or info else 6000,budget)]
        if not content:break
        messages.append(message.model_copy(update={'content':content}));budget-=len(content)
    return body.model_copy(update={'context':keep,'messages':list(reversed(messages))})

def assessor_input(check,answer):
    return {'question':check['question'],'criteria':check['criteria'],'reference':check['source_quote'],'basis':'source' if check['source_quote'] else 'model-generated','hinted':check['hinted'],'answer':answer}


def forecaster_input(body):
    return {'request':body.messages[-1].content,'task':task_summary(body.context),
        'topic':{k:v for k,v in (body.context.get('topic') or {}).items() if k in ('title','status')},
        'foundation':profile(body.context),'sourceExcerpt':body.source[:3000],
        'understandingFromSummary':((body.context.get('learningSummary') or {}).get('content') or {}).get('understanding',[])[:4]}
