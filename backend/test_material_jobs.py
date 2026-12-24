import asyncio
from concurrent.futures import ThreadPoolExecutor
import io
import uuid
import zipfile
import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from fastapi.testclient import TestClient
from backend.test_mysql import engine,store,notebook,save
from backend.db import schema as t
from backend.material_jobs import ImportStore,MAX_BYTES,file_path,validate_file
from backend.material_parser import parse_material,ParseError
from backend.import_worker import process_job,extract
from backend.app import create_app,Settings

TEXT='# 第一章\n这是用于测试异步资料导入的原文，含有足够长的正文内容。\n# 第二章\n每一个片段必须保留可定位的来源。'.encode()

@pytest.fixture
def jobs(store,tmp_path):
    book=notebook();save(store,book)
    service=ImportStore(store.engine,tmp_path,store.learner)
    service.sid=book['current']['id']
    return service

def submit(jobs,operation=None):return jobs.submit(jobs.sid,operation or uuid.uuid4().hex,'学习.md',TEXT)
def queued_now(jobs,jid):
    with jobs.engine.begin() as db:db.execute(t.import_jobs.update().where(t.import_jobs.c.id==jid).values(available_ms=0))
def expire(jobs,jid):
    with jobs.engine.begin() as db:db.execute(t.import_jobs.update().where(t.import_jobs.c.id==jid).values(lease_until_ms=0))
def parsed(jobs,job):return parse_material(file_path(jobs.root,job['version']['file_key']),job['version']['extension'])

def test_submit_is_idempotent_but_explicit_relearning_creates_a_new_version(jobs):
    op=uuid.uuid4().hex
    with ThreadPoolExecutor(max_workers=2) as pool:both=list(pool.map(lambda _:submit(jobs,op),range(2)))
    assert both[0]['id']==both[1]['id'] and len(jobs.list())==1
    assert submit(jobs)['id']!=both[0]['id']
    assert all('file_key' not in j for j in jobs.list())
    with pytest.raises(HTTPException) as e:jobs.submit(jobs.sid,op,'different.txt',TEXT)
    assert e.value.status_code==409

@pytest.mark.parametrize('name,data',[('../x.txt',TEXT),('C:\\x.txt',TEXT),('x.exe',TEXT),('x.txt',b''),('x.pdf',TEXT),('x.docx',TEXT)])
def test_file_validation_before_creating_any_job(jobs,name,data):
    with pytest.raises(HTTPException):jobs.submit(jobs.sid,uuid.uuid4().hex,name,data)
    assert jobs.list()==[] and not list(jobs.root.glob('*.bin'))

def test_ownership_and_generated_paths(jobs):
    item=submit(jobs)
    other=ImportStore(jobs.engine,jobs.root,'not-the-owner')
    with pytest.raises(HTTPException):other.get(item['id'])
    with pytest.raises(HTTPException):other.result(item['id'])
    with pytest.raises(HTTPException):other.retry(item['id'],1)
    with pytest.raises(HTTPException):other.submit(jobs.sid,'another','a.md',TEXT)
    for bad in ['../outside.bin','/tmp/file.bin','x.bin']:
        with pytest.raises(ValueError):file_path(jobs.root,bad)
    assert len(list(jobs.root.glob('*.bin')))==1

def test_atomic_claim_stages_and_duplicate_results(jobs):
    item=submit(jobs)
    with ThreadPoolExecutor(max_workers=2) as pool:claimed=list(pool.map(lambda _:jobs.claim(),range(2)))
    assert sum(x is not None for x in claimed)==1
    job=next(x for x in claimed if x)
    result=parsed(jobs,job)
    assert jobs.get(item['id'])['status']=='parsing'
    assert jobs.save_parsed(job,result) is True
    assert jobs.save_parsed(job,result) is False
    summary=jobs.claim();assert summary['stage']=='summarize'
    assert jobs.get(item['id'])['status']=='summarizing'
    assert jobs.save_summary(summary,'学习标题','忠于原文的摘要') is True
    assert jobs.save_summary(summary,'旧输出','不能重复') is False
    ready=jobs.result(item['id'])
    assert ready['status']=='ready' and ready['source']==result['text']
    assert len(ready['chunks'])==len(result['chunks'])
    for c in ready['chunks']:assert ready['source'][c['startChar']:c['endChar']]==c['text']

def test_summary_retry_preserves_parsing_and_exhausts_automatic_budget(jobs):
    item=submit(jobs);job=jobs.claim();jobs.save_parsed(job,parsed(jobs,job))
    for i in range(3):
        queued_now(jobs,item['id']);job=jobs.claim();assert job['stage']=='summarize'
        jobs.fail(job,'模型暂不可用')
    failed=jobs.get(item['id']);assert failed['status']=='failed' and failed['stageAttempts']==3
    reset=jobs.retry(item['id'],failed['stateVersion'])
    assert reset['status']=='queued' and reset['retryCount']==1
    assert jobs.retry(item['id'],failed['stateVersion'])['retryCount']==1
    new=ImportStore(jobs.engine,jobs.root,jobs.learner).claim()
    assert new['stage']=='summarize' and new['version']['parsed_ms'] is not None
    async def forbidden(*args):raise AssertionError('must not parse again')
    async def summary(text):return {'title':'恢复成功','summary':'仅重试摘要阶段'}
    asyncio.run(process_job(jobs,new,forbidden,summary))
    assert jobs.result(item['id'])['title']=='恢复成功'

def test_expired_lease_is_recovered_and_old_execution_is_fenced(jobs):
    item=submit(jobs);old=jobs.claim();assert jobs.heartbeat(old)
    expire(jobs,item['id']);assert not jobs.heartbeat(old)
    new=ImportStore(jobs.engine,jobs.root,jobs.learner).claim()
    assert new['lease_token']!=old['lease_token']
    assert jobs.save_parsed(old,parsed(jobs,old)) is False
    assert jobs.fail(old,'旧错误') is False
    assert jobs.save_parsed(new,parsed(jobs,new)) is True
    summary=jobs.claim();expire(jobs,item['id']);replacement=jobs.claim()
    assert jobs.save_summary(summary,'过时标题','过时摘要') is False
    assert jobs.save_summary(replacement,'新标题','新摘要') is True

def test_repeated_interruption_eventually_fails(jobs):
    item=submit(jobs)
    for _ in range(3):assert jobs.claim();expire(jobs,item['id'])
    assert jobs.claim() is None
    assert jobs.get(item['id'])['status']=='failed'

def test_stage_write_rolls_back_instead_of_leaving_partial_chunks(jobs):
    item=submit(jobs);job=jobs.claim();result=parsed(jobs,job)
    result['chunks'].append({**result['chunks'][0],'page':'not-an-integer'})
    with pytest.raises(sa.exc.SQLAlchemyError):jobs.save_parsed(job,result)
    with jobs.engine.connect() as db:
        assert db.execute(sa.select(sa.func.count()).select_from(t.version_chunks).where(t.version_chunks.c.version_id==item['id'])).scalar()==0
        assert db.execute(sa.select(t.versions.c.parsed_ms).where(t.versions.c.id==item['id'])).scalar() is None

def test_http_submission_returns_before_model_and_restores_status(jobs,monkeypatch):
    monkeypatch.setattr('backend.material_routes.store_for',lambda _:jobs)
    with TestClient(create_app(Settings())) as client:
        response=client.post('/api/imports',data={'sessionId':jobs.sid,'submissionId':'network-retry'},files={'file':('file.md',TEXT,'text/markdown')})
        assert response.status_code==202
        item=response.json();assert item['status']=='queued' and item['attempts']==0
        assert client.get('/api/imports').json()['items'][0]['id']==item['id']
        assert client.get('/api/imports/'+item['id']).json()['status']=='queued'
        assert client.get('/api/imports/'+item['id']+'/result').status_code==409
        assert client.post('/api/imports',data={'sessionId':jobs.sid,'submissionId':'network-retry'},files={'file':('file.md',TEXT,'text/markdown')}).json()['id']==item['id']

def test_real_parser_subprocess_and_learning_binding(jobs,store):
    item=submit(jobs);job=jobs.claim()
    asyncio.run(process_job(jobs,job)) # extraction subprocess only, no model
    summary=jobs.claim();jobs.save_summary(summary,'标题','摘要')
    result=jobs.result(item['id']);book=store.read()['notebook']
    learned=notebook()['current'];learned['id']=result['learningSessionId'];learned['materialVersionId']=result['materialVersionId'];learned['source']=result['source']
    learned['profile']['evidence']=[];learned['history']=[]
    book['archive'].append(learned)
    save(store,book,revision=1)
    assert store.read()['notebook']['archive'][0]['materialVersionId']==item['materialVersionId']
    assert jobs.get(item['id'])['learningSessionId']==learned['id']

def test_markdown_word_pdf_and_locator_extraction(tmp_path):
    path=tmp_path/'file.bin';path.write_bytes(TEXT)
    md=parse_material(path,'.md');assert {c['section'] for c in md['chunks']}=={'第一章','第二章'}
    content=io.BytesIO()
    with zipfile.ZipFile(content,'w') as z:
        z.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>第一章</w:t></w:r></w:p><w:p><w:r><w:t>这是一个用于测试资料导入功能的 Word 文档正文。</w:t></w:r></w:p></w:body></w:document>')
    path.write_bytes(content.getvalue());word=parse_material(path,'.docx');assert word['chunks'][0]['section']=='第一章'
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject,NameObject,DecodedStreamObject
    writer=PdfWriter();page=writer.add_blank_page(300,300)
    page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})})})
    stream=DecodedStreamObject();stream.set_data(b'BT /F1 12 Tf 10 200 Td (A sufficiently long text for material extraction.) Tj ET');page[NameObject('/Contents')]=writer._add_object(stream)
    with path.open('wb') as f:writer.write(f)
    pdf=parse_material(path,'.pdf');assert pdf['chunks'][0]['page']==1
    writer=PdfWriter();writer.add_blank_page(300,300)
    with path.open('wb') as f:writer.write(f)
    with pytest.raises(ParseError,match='扫描件'):parse_material(path,'.pdf')

def test_parser_rejects_oversized_text_and_malformed_word(tmp_path):
    p=tmp_path/'file.bin';p.write_text('x'*150001)
    with pytest.raises(ParseError,match='15 万'):parse_material(p,'.txt')
    p.write_bytes(b'not a zip')
    with pytest.raises(zipfile.BadZipFile):parse_material(p,'.docx')


def test_worker_timeout_keeps_successful_parse_for_retry(jobs):
    item=submit(jobs);job=jobs.claim();jobs.save_parsed(job,parsed(jobs,job));summary=jobs.claim()
    async def timeout(_):raise TimeoutError()
    asyncio.run(process_job(jobs,summary,summarizer=timeout))
    state=jobs.get(item['id']);assert state['status']=='queued' and state['stage']=='summarize'
    assert '超时' in state['error']
    queued_now(jobs,item['id']);recovered=jobs.claim();assert recovered['version']['parsed_ms'] is not None


def test_cancelled_parser_subprocess_is_killed(jobs,monkeypatch):
    submit(jobs);job=jobs.claim()
    class Process:
        returncode=None
        killed=False
        async def communicate(self):await asyncio.Event().wait()
        def kill(self):self.killed=True;self.returncode=-1
        async def wait(self):return self.returncode
    process=Process()
    async def launch(*args,**kwargs):return process
    monkeypatch.setattr('backend.import_worker.asyncio.create_subprocess_exec',launch)
    async def cancel():
        with pytest.raises(TimeoutError):await asyncio.wait_for(extract(job,jobs.root),.02)
    asyncio.run(cancel());assert process.killed


def test_upload_limit_is_500mb_without_allocating_the_file():
    assert MAX_BYTES==500*1024*1024
    validate_file('large.pdf',b'%PDF-',MAX_BYTES)
    with pytest.raises(HTTPException):validate_file('large.pdf',b'%PDF-',MAX_BYTES+1)


def test_streamed_file_larger_than_old_limit_is_saved_in_chunks(jobs):
    import io
    data=b'%PDF-'+b'x'*(6*1024*1024)
    class Bounded(io.BytesIO):
        def read(self,size=-1):
            assert 0<size<=1024*1024
            return super().read(size)
    job=jobs.submit_stream(jobs.sid,uuid.uuid4().hex,'large.pdf',Bounded(data))
    with jobs.engine.connect() as db:
        version=db.execute(sa.select(t.versions).where(t.versions.c.id==job['materialVersionId'])).mappings().one()
        assert version['size_bytes']==len(data)
        assert file_path(jobs.root,version['file_key']).stat().st_size==len(data)
