import asyncio
import base64
import json
import httpx
import pytest
from fastapi import HTTPException
from backend.github_functions import TOOLS,execute_function,choose_tools
from backend.app import DeepSeek,Settings
from backend.test_app import client_for,model_response,SETTINGS
from backend.test_github import tool_response


def call(name,args,identity='call_1'):
    return {'id':identity,'type':'function','function':{'name':name,'arguments':json.dumps(args)}}

def response(calls):
    return httpx.Response(200,json={'choices':[{'finish_reason':'tool_calls','message':{'role':'assistant','content':None,'tool_calls':calls}}]})

def test_native_discovery_and_multi_round_tool_results_are_correlated():
    rounds=0;github=[]
    def handler(request):
        nonlocal rounds
        if request.url.host=='api.github.com':
            github.append(request)
            assert 'authorization' not in request.headers
            if request.url.path=='/search/repositories':return httpx.Response(200,json={'items':[{'full_name':'user/repo','description':'教程'}]})
            if request.url.path.endswith('/contents/'):
                return httpx.Response(200,json=[{'name':'main.py','path':'main.py','type':'file'}])
            return httpx.Response(200,json={'type':'file','encoding':'base64','size':40,'content':base64.b64encode(b'print("actual code")').decode(),'html_url':'https://github.com/user/repo/blob/main/main.py'})
        body=json.loads(request.content)
        if 'tools' not in body:
            assert 'actual code' in body['messages'][0]['content']
            return model_response({'reply':'基于实际文件讲解。'})
        assert 'response_format' not in body
        assert body['tool_choice']=='auto'
        assert {t['function']['name'] for t in body['tools']}=={'github_search','github_list','github_read'}
        rounds+=1
        if rounds==1:return tool_response('github_search',{'query':'python tutorial'},'search_1')
        messages=body['messages']
        results=[m for m in messages if m['role']=='tool']
        assert results[0]['tool_call_id']=='search_1'
        assert any(m['role']=='assistant' and m.get('tool_calls',[{}])[0].get('id')=='search_1' for m in messages)
        if rounds==2:
            return response([call('github_list',{'repo':'user/repo','path':''},'list_2'),call('github_read',{'repo':'user/repo','path':'main.py'},'read_2')])
        assert [m['tool_call_id'] for m in results]==['search_1','list_2','read_2']
        return tool_response()
    with client_for(handler) as client:
        result=client.post('/api/chat',json={'messages':[{'role':'user','content':'搜索 GitHub Python 教程'}]})
        assert result.status_code==200 and result.json()['sources'][0]['path']=='main.py'
    assert rounds==3 and len(github)==3


@pytest.mark.parametrize('name,args',[
    ('delete_file',{}),('github_read',{'repo':'user/repo','path':'../secret.md'}),
    ('github_search',{'query':'x','extra':'injected'}),('github_read',{'repo':'user/repo','path':'main.py','startLine':0}),
    ('github_read',{'repo':'user/repo','path':'main.py','startLine':'2'}),('github_search',[]),
])
def test_invalid_function_or_arguments_do_not_reach_github(name,args):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:pytest.fail('invalid tool must not execute'))) as client:
            assert 'error' in await execute_function(client,call(name,args))
    asyncio.run(run())


def test_invalid_arguments_return_as_tool_error_then_model_can_correct():
    rounds=0
    def handler(request):
        nonlocal rounds
        assert request.url.host!='api.github.com'
        body=json.loads(request.content)
        if 'tools' not in body:return model_response({'reply':'工具参数错误，未读取文件。'})
        rounds+=1
        if rounds==1:
            invalid=call('github_search',{})
            invalid['function']['arguments']='{bad json'
            return response([invalid])
        assert 'error' in json.loads(body['messages'][-1]['content'])
        assert body['messages'][-1]['tool_call_id']=='call_1'
        return tool_response()
    with client_for(handler) as client:
        assert client.post('/api/chat',json={'messages':[{'role':'user','content':'搜索 GitHub 教程'}]}).status_code==200
    assert rounds==2


def test_call_budget_and_repeated_call_ids_are_bounded():
    rounds=0
    def handler(request):
        nonlocal rounds
        if request.url.host=='api.github.com':return httpx.Response(200,json={'items':[]})
        body=json.loads(request.content)
        if 'tools' not in body:return model_response({'reply':'没有找到合适资料。'})
        rounds+=1
        return tool_response('github_search',{'query':'tutorial'},'repeated')
    with client_for(handler) as client:
        result=client.post('/api/chat',json={'messages':[{'role':'user','content':'搜索 GitHub 教程'}]})
        assert result.status_code==502
    assert rounds==2
    rounds=0
    def too_many(request):
        assert request.url.host!='api.github.com'
        return response([call('github_search',{'query':'tutorial'},f'call_{i}') for i in range(6)])
    with client_for(too_many) as client:
        assert client.post('/api/chat',json={'messages':[{'role':'user','content':'搜索 GitHub 教程'}]}).status_code==502


def test_continuous_requests_stop_after_five_function_executions():
    rounds=0;executions=0
    def handler(request):
        nonlocal rounds,executions
        if request.url.host=='api.github.com':executions+=1;return httpx.Response(200,json={'items':[]})
        body=json.loads(request.content)
        if 'tools' not in body:return model_response({'reply':'搜索结束，未找到资料。'})
        rounds+=1
        return tool_response('github_search',{'query':'tutorial'},f'call_{rounds}')
    with client_for(handler) as client:
        assert client.post('/api/chat',json={'messages':[{'role':'user','content':'搜索 GitHub 教程'}]}).status_code==200
    assert executions==rounds==5


@pytest.mark.parametrize('kind',['truncated','malformed','http','timeout','network'])
def test_tool_provider_errors_are_sanitized(kind):
    def handler(request):
        if kind=='timeout':raise httpx.ReadTimeout('private')
        if kind=='network':raise httpx.ConnectError('private')
        if kind=='http':return httpx.Response(500,text='private')
        if kind=='malformed':return httpx.Response(200,text='private')
        return httpx.Response(200,json={'choices':[{'finish_reason':'length','message':{'content':None}}]})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(HTTPException) as error:await choose_tools(DeepSeek(SETTINGS,client),[])
            assert 'private' not in str(error.value.detail)
            assert error.value.status_code in (502,504)
    asyncio.run(run())
