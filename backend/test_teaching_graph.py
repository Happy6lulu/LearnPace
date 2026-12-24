import asyncio
import pytest
from backend.app import ChatRequest,ChatReply
from backend.teaching_graph import compact_body,build_teaching_graph

def body(**extra):
    return ChatRequest(messages=[{'role':'user','content':'讲解这个概念'}],**extra)

def test_memory_is_relevant_bounded_and_excludes_disputes():
    evidence=[{'id':str(i),'topicId':'current','kind':'mastery','strength':'verified','text':'依据'*400,'at':i} for i in range(30)]
    evidence+=[{'id':'disputed','topicId':'current','kind':'mastery','text':'不该出现','disputed':True},{'id':'other','topicId':'elsewhere','kind':'mastery','text':'其他主题'}]
    compact=compact_body(body(context={'topic':{'id':'current'},'profile':{'evidence':evidence},'unexpected':'private'}))
    selected=compact.context['profile']['evidence']
    assert len(selected)==8 and all(len(e['text'])<=300 for e in selected)
    assert not {'disputed','other'}&{e['id'] for e in selected}
    assert 'unexpected' not in compact.context

def test_recent_messages_and_source_have_explicit_budgets():
    request=ChatRequest(source='原文资料'*30000,messages=[{'role':'user','content':'a'*5000} for _ in range(30)])
    compact=compact_body(request)
    assert len(compact.messages)<=12 and sum(len(m.content) for m in compact.messages)<=24000
    assert len(compact.source)<=12000 and '部分原文片段' in compact.source
    assert request.source!=compact.source

@pytest.mark.parametrize('context,route',[({},'teaching'),({'github':{'repo':'owner/repo','files':[]}},'github_learning')])
def test_graph_routes_and_executes_once(context,route):
    calls=[]
    async def execute(request):calls.append(request);return ChatReply(reply='讲解内容')
    graph=build_teaching_graph(execute)
    result=asyncio.run(graph.ainvoke({'body':body(context=context)}))
    assert result['route']==route and result['result'].reply=='讲解内容' and len(calls)==1

def test_graph_rejects_model_replacement_of_program_questions():
    async def execute(_):return ChatReply(reply='作废原题。\n1. 18 × 3 = ?',observation={'kind':'misconception','text':'误区'})
    result=asyncio.run(build_teaching_graph(execute).ainvoke({'body':body(context={'practice':{'completed':0}})}))
    assert '18 × 3' not in result['result'].reply
    assert result['result'].observation is None

def test_model_failure_is_not_converted_to_success():
    async def execute(_):raise RuntimeError('failed')
    with pytest.raises(RuntimeError):asyncio.run(build_teaching_graph(execute).ainvoke({'body':body()}))


def test_cross_session_reference_survives_context_compaction_without_claiming_mastery():
    from backend.app import TEACHING_PROMPT
    reference={'sessionId':'previous','title':'Python','excerpts':[{'role':'user','text':'累了下次学'},{'role':'assistant','text':'变量和循环'}], 'evidence':[{'text':'争议','disputed':True}]}
    compact=compact_body(body(context={'learningReferences':[reference]*5}))
    refs=compact.context['learningReferences']
    assert len(refs)==3
    assert refs[0]['excerpts'][0]['text']=='累了下次学'
    assert refs[0]['evidence']==[]
    assert '旧助手讲解只证明接触过' in TEACHING_PROMPT
    assert '不意味着没有学习经历' in TEACHING_PROMPT
