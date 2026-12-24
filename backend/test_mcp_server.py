import asyncio
import base64
from pathlib import Path
import subprocess
import sys

import httpx
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError
import pytest
import sqlalchemy as sa

from backend.mcp_server import LearningReader, create_server
from backend.test_mysql import engine, store, notebook, save
from backend.db import schema as t
from backend.material_jobs import ImportStore
from backend.import_worker import process_job


def test_stdio_server_from_unrelated_directory():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, str(root / 'scripts/check_mcp.py')],
        cwd=root.parent, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=40)
    assert result.returncode == 0, result.stderr
    assert 'MCP stdio handshake' in result.stdout


def test_protocol_tools_bounds_errors_and_github_sources():
    class Reader:
        def sessions(self, limit):
            return {'sessions': [{'id': 'test', 'limit': limit}]}

    requests = []
    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={'type': 'file', 'encoding': 'base64',
            'content': base64.b64encode(b'first\nsecond\n').decode(),
            'html_url': 'https://github.com/owner/repo/blob/main/test.py'})

    async def run():
        async with Client(create_server(Reader(), httpx.MockTransport(respond))) as client:
            tools = (await client.list_tools()).tools
            assert len(tools) == 8
            assert all(tool.annotations.read_only_hint for tool in tools)
            assert not any(tool.annotations.destructive_hint for tool in tools)
            listed = await client.call_tool('list_learning_sessions', {'limit': 2})
            assert listed.structured_content['sessions'][0]['limit'] == 2
            for name, args in [('list_learning_sessions', {'limit': 21}),
                ('read_material_chunks', {'material_version_id': 'x', 'start_ordinal': -1}),
                ('search_materials', {'query': '  '}),
                ('github_read', {'repo': 'owner/repo', 'path': '../secrets.py'}),
                ('github_read', {'repo': 'owner/repo', 'path': 'test.py', 'start_line': 0})]:
                assert (await client.call_tool(name, args)).is_error
            assert requests == []
            result = await client.call_tool('github_read',
                {'repo': 'owner/repo', 'path': 'test.py', 'start_line': 2})
            assert result.structured_content['content'] == 'second\n'
            assert result.structured_content['url'].endswith('#L2-L2')
            assert 'authorization' not in requests[0].headers
    asyncio.run(run())


def test_read_only_mysql_progress_and_material_ownership(store, tmp_path, monkeypatch):
    import backend.semantic_vectors as vectors
    monkeypatch.setattr(vectors,'embed',lambda texts:[[1.,0.,0.] if 'MCP' in text else [0.,1.,0.] if 'needle' in text else [0.,0.,1.] for text in texts])
    book = notebook()
    book['current']['pendingCheck'] = None
    save(store, book)
    sid = book['current']['id']
    jobs = ImportStore(store.engine, tmp_path, store.learner)
    job = jobs.submit(sid, 'mcp-test', 'test.txt', ('MCP测试资料\n' * 20).encode())
    claimed = jobs.claim()
    async def summarize(text):
        return {'title': 'MCP资料', 'summary': '测试摘要'}
    asyncio.run(process_job(jobs, claimed, summarizer=summarize))
    reader = LearningReader(store.engine, store.learner)
    before = store.read()['revision']
    assert reader.sessions(10)['sessions'][0]['id'] == sid
    progress = reader.progress(sid)
    assert progress['topics'][0]['status'] == 'verified'
    assert 'pending_check' not in progress
    assert 'source' not in progress['topics'][0]
    assert progress['latestEstimate']['low_minutes'] == 2
    vid = job['materialVersionId']
    assert reader.materials(10)['materials'][0]['id'] == vid
    chunks = reader.excerpts(version_id=vid, query='MCP')['chunks']
    assert chunks and chunks[0]['filename'] == 'test.txt'
    assert chunks[0]['version_id'] == vid
    assert 'MCP' in chunks[0]['text']
    assert reader.excerpts(query='%')['chunks'] == []  # Unrelated query is below the semantic threshold.
    with store.engine.begin() as db:
        db.execute(t.version_chunks.update().where(t.version_chunks.c.id == chunks[0]['id']).values(content='x' * 3000 + 'needle'))
    bounded = reader.excerpts(version_id=vid, limit=1)['chunks'][0]
    assert len(bounded['text']) == 2000 and bounded['truncated']
    late_hit = reader.excerpts(version_id=vid, query='needle')['chunks'][0]
    assert 'needle' in late_hit['text'] and late_hit['truncated']
    assert late_hit['excerptStartChar'] > late_hit['start_char']
    assert late_hit['excerptEndChar'] - late_hit['excerptStartChar'] == len(late_hit['text'])
    assert 'originalLength' not in late_hit
    assert reader.excerpts(version_id=vid, start_ordinal=10000)['chunks'] == []
    other = LearningReader(store.engine, 'another-learner')
    assert other.sessions(10)['sessions'] == []
    assert other.materials(10)['materials'] == []
    assert other.excerpts(version_id=vid)['chunks'] == []
    with pytest.raises(ToolError, match='未找到可访问'):
        other.progress(sid)
    assert store.read()['revision'] == before


def test_real_embedding_searches_owned_material_semantically(store,tmp_path):
    from backend.semantic_vectors import CACHE_DIR
    if not any(CACHE_DIR.rglob('*.onnx')):pytest.skip('本地中文向量模型尚未下载')
    book=notebook();save(store,book);sid=book['current']['id']
    jobs=ImportStore(store.engine,tmp_path,store.learner)
    job=jobs.submit(sid,'semantic-test','test.txt','Python 的 for 循环可以反复执行代码。'.encode())
    claimed=jobs.claim()
    async def summarize(text):return {'title':'Python','summary':'程序学习'}
    asyncio.run(process_job(jobs,claimed,summarizer=summarize))
    result=LearningReader(store.engine,store.learner).excerpts(version_id=job['materialVersionId'],query='如何重复执行一段代码？')
    assert result['chunks'] and 'for 循环' in result['chunks'][0]['text']
    assert LearningReader(store.engine,'another-learner').excerpts(version_id=job['materialVersionId'],query='重复执行代码')['chunks']==[]


def test_bm25_recovers_material_when_embedding_misses_identifier(store,tmp_path,monkeypatch):
    from backend import semantic_vectors as vectors
    monkeypatch.setattr(vectors,'embed',lambda texts:[[1.,0.] if text=='useEffect' else [0.,1.] for text in texts])
    book=notebook();save(store,book)
    jobs=ImportStore(store.engine,tmp_path,store.learner)
    job=jobs.submit(book['current']['id'],'hybrid-test','react.txt',b'useEffect runs a callback after rendering.')
    async def summarize(text):return {'title':'React','summary':'callback'}
    asyncio.run(process_job(jobs,jobs.claim(),summarizer=summarize))
    version=job['materialVersionId'];reader=LearningReader(store.engine,store.learner)
    result=reader.excerpts(version_id=version,query='useEffect')['chunks']
    assert len(result)==1 and result[0]['similarity'] is None
    assert set(result[0]['retrieval']['routes'])=={'bm25'}
    assert len(result[0]['sourceHash'])==64 and result[0]['sourceParsedAt']
    assert result[0]['excerptEndChar']-result[0]['excerptStartChar']==len(result[0]['text'])
    assert LearningReader(store.engine,'foreign-user').excerpts(version_id=version,query='useEffect')['chunks']==[]
    with store.engine.begin() as db:
        db.execute(t.version_chunks.update().where(t.version_chunks.c.version_id==version).values(content='unrelated fruit'))
    assert reader.excerpts(version_id=version,query='useEffect')['chunks']==[]


def test_structured_search_expands_neighbors_with_verbatim_source_locations(store,tmp_path,monkeypatch):
    from backend import semantic_vectors as vectors
    monkeypatch.setattr(vectors,'embed',lambda texts:[[1.,0.] if text=='useEffect' else [0.,1.] for text in texts])
    source=('背景说明。'*350)+'\n\n前置条件需要先初始化。\n\n```javascript\nuseEffect(() => {\n  return cleanup;\n}, []);\n```\n\n后置解释说明清理函数的用途。'
    book=notebook();save(store,book)
    jobs=ImportStore(store.engine,tmp_path,store.learner)
    job=jobs.submit(book['current']['id'],'structured-test','react.txt',source.encode())
    async def summarize(text):return {'title':'React','summary':'effects'}
    asyncio.run(process_job(jobs,jobs.claim(),summarizer=summarize))
    version=job['materialVersionId']
    chunks=LearningReader(store.engine,store.learner).excerpts(version_id=version,query='useEffect')['chunks']
    assert chunks and sum(len(item['text']) for item in chunks)<=6000
    selected=next(item for item in chunks if 'useEffect' in item['text'])
    assert '前置条件' in selected['text'] and '后置解释' in selected['text']
    assert '```javascript\nuseEffect(() => {\n  return cleanup;\n}, []);\n```' in selected['text']
    assert selected['text']==source[selected['excerptStartChar']:selected['excerptEndChar']]
    assert selected['matchedRanges'] and '_context' not in selected
    assert LearningReader(store.engine,'foreign-user').excerpts(version_id=version,query='useEffect')['chunks']==[]


def test_rejoining_old_chunks_preserves_original_gap_characters(store,tmp_path,monkeypatch):
    import uuid
    from backend import semantic_vectors as vectors
    monkeypatch.setattr(vectors,'embed',lambda texts:[[1.,0.] if text=='useEffect' else [0.,1.] for text in texts])
    left='前置条件要求初始化。';right='useEffect 后置说明需要清理。';source=left+'  '+right
    book=notebook();save(store,book)
    jobs=ImportStore(store.engine,tmp_path,store.learner)
    job=jobs.submit(book['current']['id'],'gap-test','react.txt',source.encode())
    async def summarize(text):return {'title':'React','summary':'effects'}
    asyncio.run(process_job(jobs,jobs.claim(),summarizer=summarize))
    version=job['materialVersionId']
    with store.engine.begin() as db:
        db.execute(t.version_chunks.delete().where(t.version_chunks.c.version_id==version))
        for ordinal,start,text in [(0,0,left),(1,len(left)+2,right)]:
            db.execute(t.version_chunks.insert().values(id=uuid.uuid4().hex,version_id=version,ordinal=ordinal,
                page=None,section=None,start_char=start,end_char=start+len(text),content=text))
    chunks=LearningReader(store.engine,store.learner).excerpts(version_id=version,query='useEffect')['chunks']
    assert len(chunks)==1 and chunks[0]['text']==source
    assert chunks[0]['excerptStartChar']==0 and chunks[0]['excerptEndChar']==len(source)
