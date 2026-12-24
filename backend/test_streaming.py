import json
import asyncio
import httpx
import pytest
from backend.app import create_app, Settings
from backend.streaming import reply_prefix, upstream_stream
from fastapi.testclient import TestClient
from fastapi import HTTPException
from pydantic import SecretStr


def wire(parts, finish='stop', done=True):
    chunks=[{'choices':[{'delta':{'content':p},'finish_reason':None}]} for p in parts]
    chunks.append({'choices':[{'delta':{},'finish_reason':finish}]})
    return ''.join('data: '+json.dumps(c,ensure_ascii=False)+'\n\n' for c in chunks)+('data: [DONE]\n\n' if done else '')


def test_json_preview_preserves_code_and_handles_incomplete_escapes():
    assert reply_prefix('{"reply":"你好\\n    print(\\"hi\\")')=='你好\n    print("hi")'
    assert reply_prefix('{"reply":"hi\\u4f')=='hi'
    assert reply_prefix('{"reply":"hi\\')=='hi'
    assert reply_prefix('{"reply":"\\ud83d\\ude00')=='😀'


def test_stream_endpoint_emits_previews_then_validated_result():
    def handler(request):
        assert json.loads(request.content)['stream'] is True
        return httpx.Response(200,text=wire(['{"reply":"先学', '变量\\n再学循环","observation":null}']),headers={'content-type':'text/event-stream'})
    with TestClient(create_app(Settings(SecretStr('test')),httpx.MockTransport(handler))) as client:
        response=client.post('/api/chat/stream',json={'messages':[{'role':'user','content':'继续 python'}]})
        frames=[f for f in response.text.split('\n\n') if f.startswith('event:')]
        assert response.headers['content-type'].startswith('text/event-stream')
        assert 'event: preview' in frames[0] and '先学' in frames[0]
        assert 'event: done' in frames[-1]
        assert json.loads(frames[-1].split('data: ')[1])['reply']=='先学变量\n再学循环'


@pytest.mark.parametrize('finish,done', [('length',True),('stop',False)])
def test_incomplete_upstream_never_produces_success(finish,done):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:httpx.Response(200,text=wire(['{"reply":"半段"}'],finish,done)))) as client:
            with pytest.raises(HTTPException):
                await upstream_stream(client,'https://example.com',{}, {},lambda _:None)
    asyncio.run(run())


def test_upstream_failure_is_error_event_without_done_or_sensitive_error():
    with TestClient(create_app(Settings(SecretStr('test')),httpx.MockTransport(lambda _:httpx.Response(500,text='secret internal')))) as client:
        text=client.post('/api/chat/stream',json={'messages':[{'role':'user','content':'你好'}]}).text
        assert 'event: error' in text and 'event: done' not in text
        assert 'secret internal' not in text


def test_practice_preview_waits_for_validation():
    output='{"reply":"作废原题。1. 18 × 3 = ?"}'
    with TestClient(create_app(Settings(SecretStr('test')),httpx.MockTransport(lambda _:httpx.Response(200,text=wire([output]))))) as client:
        text=client.post('/api/chat/stream',json={'context':{'practice':{'completed':0}},'messages':[{'role':'user','content':'继续'}]}).text
        assert 'event: preview' not in text
        assert 'event: done' in text and '18 × 3' not in text


def test_preview_arrives_before_upstream_finishes_and_cancellation_closes_stream():
    async def run():
        emitted=asyncio.Event()
        released=asyncio.Event()
        closed=asyncio.Event()
        class Gated(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield wire(['{"reply":"先到的文字']).split('data: {"choices": [{"delta": {},')[0].encode()
                await released.wait()
            async def aclose(self):
                closed.set()
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:httpx.Response(200,stream=Gated()))) as client:
            task=asyncio.create_task(upstream_stream(client,'https://example.com',{}, {},lambda text:emitted.set()))
            await asyncio.wait_for(emitted.wait(),1)
            assert not task.done()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert closed.is_set()
    asyncio.run(run())
