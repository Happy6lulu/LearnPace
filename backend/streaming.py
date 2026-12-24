"""True upstream SSE with bounded, JSON-decoded reply previews."""
import json
import re
from contextvars import ContextVar
import httpx
from fastapi import HTTPException
from backend.agent_trace import annotate,token_usage

preview_sink = ContextVar('preview_sink', default=None)


def reply_prefix(content):
    match = re.search(r'"reply"\s*:\s*"((?:\\.|[^"\\])*)', content)
    if not match:
        return ''
    prefix = match.group(1)
    # Incomplete escape/unicode sequences stay hidden until the next chunk.
    for trim in range(min(12, len(prefix)) + 1):
        candidate = prefix[:len(prefix)-trim] if trim else prefix
        try:
            decoded = json.loads('"' + candidate + '"')
            # Avoid sending an isolated half of a JSON UTF-16 surrogate pair.
            return decoded.encode('utf-16', 'surrogatepass').decode('utf-16', 'ignore')
        except (ValueError, UnicodeError):
            continue
    return ''


async def upstream_stream(client, url, headers, payload, sink):
    content = ''
    finish = None
    done = False
    previous = ''
    usage = None
    provider_model = None
    async with client.stream('POST', url, headers=headers, json={**payload, 'stream': True,
                            'stream_options':{'include_usage':True}}) as response:
        annotate(upstreamStatus=response.status_code)
        if response.status_code != 200:
            raise HTTPException(502, f'DeepSeek 请求失败（{response.status_code}），请稍后重试。')
        async for line in response.aiter_lines():
            if not line.startswith('data:'):
                continue
            data = line[5:].strip()
            if data == '[DONE]':
                done = True
                break
            try:
                event = json.loads(data)
                # Usage may arrive in a final frame with choices=[]; never sum cumulative frames.
                if isinstance(event.get('usage'),dict):
                    usage=event['usage']
                    annotate(usage=token_usage(usage))
                if isinstance(event.get('model'),str):provider_model=event['model']
                choices = event.get('choices', [])
                if not choices:
                    continue
                choice = choices[0]
                delta = choice.get('delta', {}).get('content') or ''
                if not isinstance(delta, str):
                    raise ValueError('invalid delta')
                content += delta
                if len(content) > 100000:
                    raise ValueError('oversized stream')
                finish = choice.get('finish_reason') or finish
                preview = reply_prefix(content)
                if preview != previous:
                    sink(preview)
                    previous = preview
            except (ValueError, TypeError, AttributeError, IndexError):
                raise HTTPException(502, '模型流式回复不完整，请重试。') from None
    if not done or finish != 'stop':
        raise HTTPException(502, '模型流式回复未完整结束，请重试。')
    return httpx.Response(200, json={'choices':[{'finish_reason':finish,'message':{'content':content}}],
                                   'usage':usage,'model':provider_model})
