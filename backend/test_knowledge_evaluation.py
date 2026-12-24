"""Current parent-context selection uses RRF only, with no score rejection gate."""
import pytest
from backend import knowledge_rag as rag


@pytest.fixture
def context(monkeypatch):
    config={'top_k':5,'candidates':20,'token_budget':4096,'tokenizer_path':''}
    monkeypatch.setattr(rag,'settings',lambda:config)
    children=[({'parent_id':identity,'excerptStartChar':0,'excerptEndChar':4,'text':'text'},score)
              for identity,score in [('a',0.0002),('b',0.0001)]]
    parents={identity:{'parent_id':identity,'text':'parent '+identity,'excerptStartChar':0,'excerptEndChar':8}
             for identity in ('a','b')}
    return children,lambda child:parents.get(child['parent_id'])


def test_rrf_order_survives_even_when_scores_are_small(context):
    hits,load=context
    result=rag.finish('question',hits,load)
    assert [p['parent_id'] for p in result['chunks']]==['a','b']
    status=result['ragStatus']
    assert status['status']=='sufficient' and status['rankingMethod']=='weighted_rrf'
    assert not {'threshold','thresholdApplied','reranker'} & status.keys()
    assert status['relevanceVerified'] is False
    assert not hasattr(rag,'rerank')
    assert all('rerankScore' not in m for p in result['chunks'] for m in p['matchedRanges'])


def test_missing_candidates_remain_structured_insufficient(context):
    _,load=context
    result=rag.finish('question',[],load)
    assert result['chunks']==[] and result['ragStatus']['reason']=='no_candidates'


def test_unavailable_parents_are_not_sent(context):
    hits,_=context
    result=rag.finish('question',hits,lambda child:None)
    assert result['chunks']==[] and result['ragStatus']['reason']=='no_valid_parent_within_budget'


def test_duplicate_parents_are_sent_only_once(context):
    hits,load=context
    result=rag.finish('question',[hits[0],hits[0],hits[1]],load)
    assert [p['parent_id'] for p in result['chunks']]==['a','b']


def test_removed_reranker_configuration_is_ignored(monkeypatch):
    from backend.rag_config import settings
    monkeypatch.setenv('RAG_CANDIDATES','12')
    monkeypatch.setenv('RAG_RELEVANCE_THRESHOLD','not-a-number')
    monkeypatch.setenv('RAG_RERANK_TIMEOUT','not-a-number')
    monkeypatch.setenv('RAG_RERANK_CANDIDATES','not-a-number')
    config=settings()
    assert config['candidates']==12
    assert not {'model_dir','threshold','timeout'} & config.keys()
