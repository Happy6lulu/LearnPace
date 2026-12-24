import io
import uuid
import pytest
from fastapi import HTTPException
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject,NameObject,DecodedStreamObject
from backend.material_parser import parse_material,ParseError
from backend.material_jobs import validate_page_range,ImportStore,file_path
from backend.test_material_jobs import jobs
from backend.test_mysql import engine,store
from backend.import_worker import extract
import asyncio

def pdf_bytes(count=3):
    writer=PdfWriter()
    for i in range(count):
        page=writer.add_blank_page(300,300)
        page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})})})
        stream=DecodedStreamObject();stream.set_data(f'BT /F1 12 Tf 10 200 Td (Page {i+1} contains sufficiently long learning content.) Tj ET'.encode())
        page[NameObject('/Contents')]=writer._add_object(stream)
    output=io.BytesIO();writer.write(output);return output.getvalue()

def test_pdf_range_extracts_only_selected_pages_with_original_locators(tmp_path):
    path=tmp_path/'book.pdf';path.write_bytes(pdf_bytes())
    full=parse_material(path,'.pdf');selected=parse_material(path,'.pdf',2,3)
    assert 'Page 1' in full['text'] and 'Page 1' not in selected['text']
    assert {c['page'] for c in selected['chunks']}=={2,3}
    for c in selected['chunks']:assert selected['text'][c['startChar']:c['endChar']]==c['text']
    with pytest.raises(ParseError,match='共 3 页'):parse_material(path,'.pdf',2,4)

def test_range_avoids_unselected_extraction_and_full_limit_forces_choice(tmp_path,monkeypatch):
    path=tmp_path/'book.pdf';path.write_bytes(pdf_bytes(1))
    visited=[]
    class Page:
        def __init__(self,index):self.index=index
        def extract_text(self):visited.append(self.index);return 'learning content '*4
    class Reader:
        is_encrypted=False
        pages=[Page(i) for i in range(600)]
    monkeypatch.setattr('backend.material_parser.PdfReader',lambda _:Reader())
    with pytest.raises(ParseError,match='指定页码'):parse_material(path,'.pdf')
    assert visited==[]
    result=parse_material(path,'.pdf',501,502)
    assert visited==[500,501] and result['chunks'][0]['page']==501

def test_pdf_text_limit_stops_early_and_requires_smaller_range(tmp_path,monkeypatch):
    path=tmp_path/'book.pdf';path.write_bytes(pdf_bytes())
    monkeypatch.setattr('backend.material_parser.MAX_CHARS',60)
    with pytest.raises(ParseError,match='更小的页码'):parse_material(path,'.pdf')

@pytest.mark.parametrize('extension,start,end',[('.pdf',None,2),('.pdf',0,1),('.pdf',3,2),('.pdf',1,501),('.txt',1,2)])
def test_invalid_ranges_rejected(extension,start,end):
    with pytest.raises(HTTPException):validate_page_range(extension,start,end)

def test_saved_pdf_can_require_range_and_retry_without_reupload(jobs):
    item=jobs.submit_stream(jobs.sid,uuid.uuid4().hex,'book.pdf',io.BytesIO(pdf_bytes()))
    assert item['pageStart'] is None and item['rangeRequired'] is False
    old=jobs.claim();jobs.fail(old,'提取文字超过 15 万字符，请指定页码范围。',True)
    failed=jobs.get(item['id']);assert failed['rangeRequired']
    with pytest.raises(HTTPException):jobs.retry(item['id'],failed['stateVersion'])
    changed=jobs.retry(item['id'],failed['stateVersion'],2,3)
    assert changed['status']=='queued' and changed['pageStart']==2
    assert jobs.save_parsed(old,{'text':'stale','chunks':[]}) is False
    assert jobs.retry(item['id'],failed['stateVersion'],1,1)['pageStart']==2
    current=ImportStore(jobs.engine,jobs.root,jobs.learner).claim()
    result=asyncio.run(extract(current,jobs.root))
    assert 'Page 1' not in result['text'] and result['chunks'][0]['page']==2
    assert jobs.save_parsed(current,result)
    summary=jobs.claim();jobs.save_summary(summary,'部分内容','第2至3页')
    assert jobs.result(item['id'])['pageStart']==2
    assert len(list(jobs.root.glob('*.bin')))==1

def test_range_part_of_upload_idempotency_and_owner_boundary(jobs):
    op=uuid.uuid4().hex;data=pdf_bytes()
    a=jobs.submit_stream(jobs.sid,op,'book.pdf',io.BytesIO(data),2,3)
    assert jobs.submit_stream(jobs.sid,op,'book.pdf',io.BytesIO(data),2,3)['id']==a['id']
    with pytest.raises(HTTPException):jobs.submit_stream(jobs.sid,op,'book.pdf',io.BytesIO(data),1,2)
    with pytest.raises(HTTPException):ImportStore(jobs.engine,jobs.root,'other').retry(a['id'],1,1,2)

def test_http_range_upload_and_required_retry_contract(jobs,monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app import create_app,Settings
    monkeypatch.setattr('backend.material_routes.store_for',lambda _:jobs)
    with TestClient(create_app(Settings())) as client:
        response=client.post('/api/imports',data={'sessionId':jobs.sid,'submissionId':uuid.uuid4().hex,'pageStart':'2','pageEnd':'3'},files={'file':('book.pdf',pdf_bytes(),'application/pdf')})
        assert response.status_code==202 and response.json()['pageStart']==2
        item=response.json();claimed=jobs.claim();jobs.fail(claimed,'提取文字超过 15 万字符，请指定更小的页码范围。',True)
        failed=jobs.get(item['id'])
        assert client.post(f"/api/imports/{item['id']}/retry",json={'stateVersion':failed['stateVersion']}).status_code==422
        retried=client.post(f"/api/imports/{item['id']}/retry",json={'stateVersion':failed['stateVersion'],'pageStart':3,'pageEnd':3})
        assert retried.status_code==200 and retried.json()['pageStart']==3
        invalid=client.post('/api/imports',data={'sessionId':jobs.sid,'submissionId':uuid.uuid4().hex,'pageStart':'3','pageEnd':'2'},files={'file':('book.pdf',pdf_bytes(),'application/pdf')})
        assert invalid.status_code==422
