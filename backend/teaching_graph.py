"""Bounded learning context and LangGraph request orchestration.
Conversation persistence remains in MySQL; graph state is scoped to one request.
"""
import re
import hashlib
import json
from typing import TypedDict,Any
from langgraph.graph import StateGraph,START,END

class TeachingState(TypedDict,total=False):
    body:Any
    result:Any
    route:str
    invocation:Any
    followup:bool

def compact_body(body, vector_store=None):
    context=body.context
    topic=context.get('topic') if isinstance(context.get('topic'),dict) else {}
    tid=topic.get('id')
    profile=context.get('profile') if isinstance(context.get('profile'),dict) else {}
    evidence=profile.get('evidence') if isinstance(profile.get('evidence'),list) else []
    selected=[e for e in evidence if isinstance(e,dict) and not e.get('disputed') and (e.get('topicId')==tid or e.get('kind')=='preference')]
    selected=sorted(selected,key=lambda e:e.get('at',0),reverse=True)[:8]
    memory=[{k:e[k] for k in ('id','topicId','kind','strength','at') if k in e}|{'text':str(e.get('text',''))[:300]} for e in selected]
    keep={k:context[k] for k in ('task','github','timing','practice','pendingCheck','sessionId','requestId','curriculum','learningSummary','contextInfo','durationForecast') if k in context}
    repo=context.get('github',{}).get('repo','') if isinstance(context.get('github'),dict) else ''
    task=context.get('task') if isinstance(context.get('task'),dict) else {}
    task_identity={k:task[k] for k in ('title','goal','kind') if k in task}
    keep['sourceHash']=hashlib.sha256((body.source+('\0'+str(repo) if repo else '')+('\0'+json.dumps(task_identity,sort_keys=True,ensure_ascii=False) if task_identity else '')).encode()).hexdigest()
    if keep.get('curriculum'):
        from backend.agent_contracts import Curriculum
        from pydantic import ValidationError
        try:keep['curriculum']=Curriculum.model_validate(keep['curriculum']).model_dump()
        except (ValidationError,TypeError):keep.pop('curriculum',None)
    if isinstance(keep.get('task'),dict):keep['task']={k:keep['task'][k] for k in ('title','goal','kind','totalUnits','maxNumber','operations','initialLow','initialHigh') if k in keep['task']}
    keep['topic']={k:topic[k] for k in ('id','title','status','base') if k in topic}
    keep['profile']={'evidence':memory}
    references=context.get('learningReferences',[])
    if isinstance(references,list):
        keep['learningReferences']=[{
            'sessionId':str(r.get('sessionId',''))[:100],
            'title':str(r.get('title',''))[:120],
            'goal':str(r.get('goal',''))[:200],
            'excerpts':[{'role':e['role'],'text':str(e.get('text',''))[:700]} for e in r.get('excerpts',[])[:6] if isinstance(e,dict) and e.get('role') in ('user','assistant')],
            'evidence':[{'kind':str(e.get('kind',''))[:30],'strength':str(e.get('strength',''))[:30],'text':str(e.get('text',''))[:200]} for e in r.get('evidence',[])[:4] if isinstance(e,dict) and not e.get('disputed')],
        } for r in references[:3] if isinstance(r,dict) and isinstance(r.get('excerpts',[]),list) and isinstance(r.get('evidence',[]),list)]
    source=body.source
    if source.strip() and vector_store and context.get('sessionId'):
        from backend.knowledge_rag import prepare_source
        source,rag_status=prepare_source(body,vector_store)
        keep['ragStatus']=rag_status
    elif len(source)>12000:
        # The embedding model has a limited input window: keep chunks small and retain original offsets.
        from backend.semantic_vectors import embed,cosine
        from backend.retrieval_chunks import split_text,with_context,expand_hits
        spans=with_context(source,split_text(source),group='current-source')
        sections=[(span['start'],span['text']) for span in spans]
        by_offset={span['start']:span for span in spans}
        if vector_store and context.get('sessionId'):
            from backend.hybrid_retrieval import search
            sid=context['sessionId']
            def batches():
                for start in range(0,len(sections),128):
                    yield [(str(offset),part,{'offset':offset,'text':part,'_context':by_offset[offset]['_context']}) for offset,part in sections[start:start+128]]
            hits=search(vector_store.engine,vector_store.learner,'session-source:'+sid,batches(),
                        body.messages[-1].content[:2000],minimum=-1)
            ranked=[((item['offset'],item['text']),score) for item,score in hits]
        else:
            unique=list(dict.fromkeys(part for _,part in sections))
            vectors=embed([body.messages[-1].content[:2000]]+unique)
            by_text=dict(zip(unique,vectors[1:]))
            ranked=sorted(((section,cosine(vectors[0],by_text[section[1]])) for section in sections),key=lambda item:item[1],reverse=True)[:5]
        if vector_store and context.get('sessionId'):
            selected=[item for item,_ in hits]
        else:
            selected=[{'offset':offset,'text':part,'_context':by_offset[offset]['_context']} for (offset,part),_ in ranked]
        expanded=expand_hits(selected)
        source='【仅提供部分原文片段，未覆盖全文；已补充相邻上下文】\n'+'\n\n'.join(
            f"【原文字符 {item['excerptStartChar']} 起】\n{item['text']}" for item in sorted(expanded,key=lambda item:item['excerptStartChar']))
    info=context.get('contextInfo') or {}
    messages=[];budget=info.get('budgetChars',24000)
    for index,message in enumerate(reversed(body.messages[-info.get('recentLimit',12):])):
        content=message.content[:min(budget,12000 if index==0 or info else 6000)]
        if not content or budget<=0:break
        messages.append(message.model_copy(update={'content':content}));budget-=len(content)
    return body.model_copy(update={'source':source,'context':keep,'messages':list(reversed(messages))})

def build_teaching_graph(execute,controller=None,planner=None,assessor=None,*,agent_executor=None,transition=None,vector_store=None):
    def prepare(state):
        body=compact_body(state['body'],vector_store)
        github=bool(body.context.get('github') or re.search(r'github|hello[ -]claude[ -]code',body.messages[-1].content,re.I))
        return {'body':body,'route':'github_learning' if github else 'teaching'}
    async def teach(state):return {'result':await execute(state['body'])}
    async def supervise(state):
        if not controller:return {}
        decision=await controller(state['body'])
        return decision if isinstance(decision,dict) else {'route':decision}
    async def run_agent(state):
        result=await agent_executor(state['body'],state['invocation'])
        if hasattr(result,'ragStatus') and result.ragStatus is None:result.ragStatus=state['body'].context.get('ragStatus')
        return {'result':result}
    async def advance(state):
        return await transition(state) if transition else {'followup':False}
    async def plan(state):return {'result':await planner(state['body'])}
    async def assess(state):return {'result':await assessor(state['body'])}
    def validate(state):
        result=state['result'];body=state['body']
        if body.context.get('practice') and (re.search(r'(?:^|\n)\s*\d+[.、)]\s*\d+\s*[×÷+−*/-]\s*\d+\s*=\s*[?？]',result.reply) or re.search(r'作废|本组\s*\d+/\d+\s*正确',result.reply)):
            result=result.model_copy(update={'reply':'练习题组和评分由程序保存。请返回当前题组作答；讲解不会替换题目或改变成绩。','observation':None,'asksCheck':False})
        return {'result':result}
    graph=StateGraph(TeachingState)
    graph.add_node('prepare_context',prepare)
    graph.add_node('main_agent',supervise)
    graph.add_node('validate_result',validate)
    graph.add_edge(START,'prepare_context')
    graph.add_edge('prepare_context','main_agent')
    if agent_executor:
        graph.add_node('call_agent',run_agent)
        graph.add_edge('main_agent','call_agent')
        if transition:
            graph.add_node('learning_transition',advance)
            graph.add_edge('call_agent','learning_transition')
            graph.add_conditional_edges('learning_transition',lambda state:'call_agent' if state['followup'] else 'validate_result')
        else:graph.add_edge('call_agent','validate_result')
    else:
        # Preserve the standalone teaching-graph API used without a commander.
        for name,node in (('teaching',teach),('github_learning',teach),('planning',plan),('assessment',assess)):
            graph.add_node(name,node)
            graph.add_edge(name,'validate_result')
        graph.add_conditional_edges('main_agent',lambda state:state['route'],{'teaching':'teaching','github_learning':'github_learning','planning':'planning','assessment':'assessment'})
    graph.add_edge('validate_result',END)
    return graph.compile()
