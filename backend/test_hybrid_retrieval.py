from types import SimpleNamespace
from uuid import uuid4
import math

import pytest
from sqlalchemy.engine import make_url

from backend import hybrid_retrieval as hybrid


def test_tokenization_preserves_code_and_handles_chinese():
    tokens=hybrid.tokenize('如何使用 useEffect、ERR_CONNECTION_RESET、C++、foo.bar？依赖数组')
    assert {'useeffect','err_connection_reset','c++','foo.bar','依赖','赖数','数组'}<=set(tokens)
    assert '如何' not in tokens and 'err' not in tokens


def test_bm25_uses_document_frequency_tf_saturation_and_length():
    index=hybrid.BM25('rare rare')
    index.add('a','rare',{'_hybridId':'a'})
    index.add('b','common common common',{'_hybridId':'b'})
    hits=index.rank()
    expected=math.log(1+1.5/1.5)*2.2/(1+1.2*(0.25+0.75/2))
    assert hits==[({'_hybridId':'a'},pytest.approx(expected))]
    assert hybrid.BM25('!!!').rank()==[]


@pytest.fixture
def corpus(monkeypatch):
    query='useEffect dependency list'
    calls=[]
    def embed(texts):
        calls.extend(texts)
        return [[1.,0.] if text==query or 'semantic' in text else [0.,1.] for text in texts]
    monkeypatch.setattr(hybrid.chroma_index.vectors,'embed',embed)
    engine=SimpleNamespace(url=make_url('mysql+pymysql://localhost/time_agent_test'))
    learner=uuid4().hex
    items=[('exact','useEffect dependency list prevents repeated callbacks',{'text':'useEffect dependency list prevents repeated callbacks','version_id':'a','ordinal':0}),
           ('meaning','semantic React callback reruns after rendering',{'text':'semantic React callback reruns after rendering','version_id':'b','ordinal':0})]
    return engine,learner,items,query,calls


def test_real_chroma_hybrid_recovers_keyword_missed_by_vectors(corpus):
    engine,learner,items,query,calls=corpus
    pure=hybrid.chroma_index.search(engine,learner,'baseline',[items],query)
    assert all('useEffect' not in payload['text'] for payload,_ in pure)
    hits=hybrid.search(engine,learner,'material',[items],query)
    assert 'useEffect' in hits[0][0]['text'] and hits[0][0]['similarity'] is None
    assert set(hits[0][0]['retrieval']['routes'])=={'bm25'}
    assert any('vector' in payload['retrieval']['routes'] for payload,_ in hits)
    assert all('_hybridId' not in payload for payload,_ in hits)
    calls.clear()
    assert hybrid.search(engine,learner,'material',[items],query)==hits
    assert calls==[query]


def test_both_routes_filter_versions_and_delete_stale_candidates(corpus):
    engine,learner,items,query,_=corpus
    hits=hybrid.search(engine,learner,'material',[items],query,where={'version_id':'b'},
                       eligible=lambda item:item['version_id']=='b')
    assert len(hits)==1 and hits[0][0]['version_id']=='b'
    assert hybrid.search(engine,learner,'material',[items],query,where={'version_id':'foreign'},
                         eligible=lambda item:item['version_id']=='foreign')==[]
    assert hybrid.search(engine,learner,'material',[],query)==[]
    assert hybrid.search(engine,'other-user','material',[],query)==[]


def test_edited_material_does_not_keep_old_keyword_matches(corpus):
    engine,learner,items,query,_=corpus
    assert hybrid.search(engine,learner,'material',[items],query)[0][0]['similarity'] is None
    changed=[('exact','fruit',items[0][2]|{'text':'fruit'}),items[1]]
    hits=hybrid.search(engine,learner,'material',[changed],query)
    assert len(hits)==1 and hits[0][0]['version_id']=='b'
    assert 'bm25' not in hits[0][0]['retrieval']['routes']


def test_fusion_deduplicates_and_does_not_add_raw_scores():
    payload={'_hybridId':'a','text':'python'}
    hits=hybrid.fuse([(payload,1000)],[(payload,0.8)])
    assert len(hits)==1
    details=hits[0][0]['retrieval']
    assert details['fusionScore']==pytest.approx(1/61)
    assert details['score']==details['fusionScore']==hits[0][1]
    assert details['routes']['bm25']['score']==1000
    assert hits[0][0]['similarity']==0.8


def test_keyword_coverage_cannot_override_rrf_ranking():
    keyword={'_hybridId':'keyword','text':'useEffect ERR_CONNECTION_RESET foo.bar'}
    both={'_hybridId':'both','text':'Explains the behavior in different words.'}
    hits=hybrid.fuse([(keyword,1000),(both,1)],[(both,0.8)])
    assert hits[0][0]['text']==both['text']
    assert hits[0][1]==pytest.approx(0.55/62+0.45/61)
    assert hits[1][1]==pytest.approx(0.55/61)
    for payload,score in hits:
        details=payload['retrieval']
        assert details['method']=='bm25-chroma-rrf-v2'
        assert details['score']==details['fusionScore']==score
        assert not {'termCoverage','identifierCoverage','heuristicBonus'} & details.keys()
