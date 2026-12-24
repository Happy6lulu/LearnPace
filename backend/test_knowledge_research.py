import asyncio
from types import SimpleNamespace
import httpx
import pytest
from backend.app import ChatRequest
from backend.knowledge_research import EvidenceDecision,supplement,web_search,public_url


def body():
    return ChatRequest(source='current passage',messages=[{'role':'user','content':'question'}],
        context={'ragStatus':{'status':'sufficient'}})


class Model:
    def __init__(self,*decisions):self.decisions=list(decisions)
    async def complete(self,messages,schema):
        assert schema is EvidenceDecision
        return self.decisions.pop(0)


def decision(enough):return EvidenceDecision(enough=enough,reason='evidence judgement',queries=['rewritten query'])


def test_current_evidence_sufficient_does_not_search():
    def forbidden(*args):raise AssertionError('Unexpected search')
    result,sources=asyncio.run(supplement(body(),object(),Model(decision(True)),local_search=forbidden,search_web=forbidden))
    assert result.source==body().source and sources==[]
    assert result.context['research']['status']=='not_needed'


def test_local_before_web_and_return_actual_source():
    calls=[]
    def local(query):calls.append('local');return {'chunks':[]}
    async def web(query):calls.append('web');return {'sources':[{'type':'web_snippet','url':'https://docs.example.com/a','text':'answer'}]}
    result,sources=asyncio.run(supplement(body(),object(),Model(decision(False),decision(False)),local_search=local,search_web=web))
    assert calls==['local','web'] and sources[0]['url']=='https://docs.example.com/a'
    assert 'answer' in result.source and result.context['research']['status']=='supplemented'


def test_local_success_avoids_web_and_uses_owned_results():
    def local(query):return {'chunks':[{'parent_id':'p','version_id':'v','text':'local evidence',
        'excerptStartChar':0,'excerptEndChar':14,'filename':'notes.md'}]}
    async def forbidden(query):raise AssertionError('Unexpected web')
    result,sources=asyncio.run(supplement(body(),object(),Model(decision(False),decision(True)),local_search=local,search_web=forbidden))
    assert len(sources)==1 and sources[0]['version_id']=='v'
    assert result.context['research']['events']==[{'stage':'local','resultCount':1}]


def test_failure_is_unresolved_not_refusal_or_fake_search():
    async def unavailable(query):return {'sources':[],'error':'web_search_unconfigured'}
    result,sources=asyncio.run(supplement(body(),object(),Model(decision(False),decision(False)),
        local_search=lambda query:{'chunks':[]},search_web=unavailable))
    assert result.source=='' and sources==[]
    assert result.context['research']['status']=='unresolved'
    assert result.context['research']['events'][-1]['error']=='web_search_unconfigured'


def test_timeout_keeps_teacher_path_available():
    class Slow:
        async def complete(self,*args):await asyncio.sleep(1)
    result,sources=asyncio.run(supplement(body(),object(),Slow(),local_search=lambda q:{},timeout=.01))
    assert result.source==body().source and sources==[]
    assert result.context['research']['events'][-1]['error']=='timeout'


def test_unconfigured_web_does_not_make_network_calls(monkeypatch):
    monkeypatch.setenv('TAVILY_API_KEY','')
    def forbidden(request):raise AssertionError('Unexpected network')
    result=asyncio.run(web_search('query',transport=httpx.MockTransport(forbidden)))
    assert result=={'sources':[],'error':'web_search_unconfigured'}


def test_web_adapter_only_returns_bounded_public_snippets(monkeypatch):
    monkeypatch.setenv('TAVILY_API_KEY','private-unit-test-key')
    def respond(request):
        assert request.url==httpx.URL('https://api.tavily.com/search')
        assert request.headers['authorization']=='Bearer private-unit-test-key'
        return httpx.Response(200,json={'results':[
            {'url':'https://localhost/a','content':'private'},
            {'url':'javascript:alert(1)','content':'bad'},
            {'url':'https://docs.example.com/a','title':'Docs','content':'x'*2000}]})
    result=asyncio.run(web_search('query',transport=httpx.MockTransport(respond)))
    assert len(result['sources'])==1 and len(result['sources'][0]['text'])==900
    assert result['sources'][0]['type']=='web_snippet'
    assert not public_url('https://127.0.0.1/a')


def test_recovery_does_not_create_check_from_other_material(monkeypatch):
    from backend.app import ChatReply,PlanReply
    from backend.learning_agents import LearningAgents
    async def recovered(body,store,model):
        return body.model_copy(update={'source':'supplement','context':body.context|{'research':{'attempted':True}}}),[
            {'type':'web_snippet','url':'https://docs.example.com/a','title':'Docs','text':'supplement'}]
    monkeypatch.setattr('backend.knowledge_research.supplement',recovered)
    async def teach(prepared):
        return ChatReply(reply='answer',asksCheck=True,checkDraft={'question':'q','criteria':['c'],'sourceQuote':'supplement'})
    agents=LearningAgents(Model(),SimpleNamespace(),teach,ChatReply,PlanReply)
    result=asyncio.run(agents._teach(body()))
    assert result.check is None and result.checkDraft is None and not result.asksCheck
    assert result.sources[0]['path']=='Docs' and result.sources[0]['url']=='https://docs.example.com/a'
