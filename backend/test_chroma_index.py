from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.engine import make_url

from backend import chroma_index as index


@pytest.fixture
def scope(monkeypatch):
    calls=[]
    def embed(texts):
        calls.append(list(texts))
        return [[1.,0.] if 'python' in text else [0.,1.] for text in texts]
    monkeypatch.setattr(index.vectors,'embed',embed)
    return SimpleNamespace(url=make_url('mysql+pymysql://localhost/time_agent_test')),uuid4().hex,calls


def test_real_chroma_reuses_vectors_updates_and_prunes(scope):
    engine,learner,calls=scope
    items=[('a','python loops',{'text':'python loops','offset':300}),('b','fruit',{'text':'fruit'})]
    def search(items):return index.search(engine,learner,'material',[items],'python')
    hits=search(items)
    assert hits[0][0]['offset']==300 and hits[0][1]==pytest.approx(1)
    calls.clear()
    # Reopen the persistent collection through a new client wrapper.
    index.client.cache_clear()
    assert search(items)==hits and calls==[['python']]
    assert search([('a','fruit',{'text':'changed'}),items[1]])==[]
    assert search([])==[]
    collection=index.client(str(index.index_path())).get_collection(index.collection_name(engine,learner,'material'))
    assert collection.count()==0


def test_user_database_and_scope_isolation(scope):
    engine,learner,_=scope
    private=[('a','python',{'text':'private'})]
    assert index.search(engine,learner,'material',[private],'python')
    assert index.search(engine,'another-user','material',[],'python')==[]
    assert index.search(engine,learner,'history',[],'python')==[]
    other=SimpleNamespace(url=make_url('mysql+pymysql://localhost/another_test'))
    assert index.collection_name(engine,learner,'material')!=index.collection_name(other,learner,'material')


def test_version_and_ordinal_filters_do_not_rebuild_other_materials(scope):
    engine,learner,calls=scope
    items=[('a','python',{'version_id':'a','ordinal':0}),
           ('b','python',{'version_id':'b','ordinal':2})]
    hits=index.search(engine,learner,'material',[items],'python',where={'version_id':'a'})
    assert [item['version_id'] for item,_ in hits]==['a']
    calls.clear()
    hits=index.search(engine,learner,'material',[items],'python',where={'ordinal':{'$gte':2}})
    assert [item['version_id'] for item,_ in hits]==['b'] and calls==[['python']]
    assert index.search(engine,learner,'material',[items],'python',where={'version_id':'foreign'})==[]


def test_empty_ann_result_is_verified_without_reembedding_sources(scope,monkeypatch):
    from chromadb.api.models.Collection import Collection
    engine,learner,calls=scope
    items=[('a','python',{'version_id':'a','ordinal':0}),('b','fruit',{'version_id':'b','ordinal':0})]
    index.search(engine,learner,'material',[items],'python')
    calls.clear()
    monkeypatch.setattr(Collection,'query',lambda *args,**kwargs:{'metadatas':[[]],'distances':[[]]})
    hits=index.search(engine,learner,'material',[items],'python',where={'version_id':'a'})
    assert hits==[({'version_id':'a','ordinal':0},pytest.approx(1))] and calls==[['python']]
    assert index.search(engine,learner,'material',[items],'python',where={'version_id':'b'})==[]


def test_teaching_long_source_uses_persistent_chroma(scope):
    from backend.app import ChatRequest
    from backend.teaching_graph import compact_body
    engine,learner,calls=scope
    store=SimpleNamespace(engine=engine,learner=learner)
    body=ChatRequest(source=('fruit '*60)*45+'python loops '*30,
                     messages=[{'role':'user','content':'python'}],context={'sessionId':'test'})
    result=compact_body(body,store)
    assert 'python loops' in result.source and '原文字符' in result.source
    calls.clear()
    assert compact_body(body,store).source==result.source and calls==[['python']]


def test_batch_limit_failure_recovery_and_model_change(scope,monkeypatch):
    engine,learner,calls=scope
    items=[(str(i),'python',{'id':i}) for i in range(260)]
    assert len(index.search(engine,learner,'material',[items],'python'))==5
    assert max(map(len,calls))<=128
    def broken():
        yield [('new','python',{'id':'new'})]
        raise RuntimeError('source unavailable')
    with pytest.raises(RuntimeError,match='source unavailable'):
        index.search(engine,learner,'material',broken(),'python')
    assert index.search(engine,learner,'material',[],'python')==[]
    name=index.collection_name(engine,learner,'material')
    monkeypatch.setattr(index.vectors,'MODEL_NAME','other-model')
    assert index.collection_name(engine,learner,'material')!=name
