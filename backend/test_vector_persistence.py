import uuid
import pytest
import sqlalchemy as sa
from backend.db import schema as t
from backend.agent_store import AgentStore,now
from backend.duration_service import DurationService
from backend.test_duration_service import proposal,historical_session,seed_record
from backend.test_learning_agents import setup
from backend.test_mysql import engine,store
from backend import semantic_vectors as vectors


def test_oldest_matching_record_is_found_beyond_200_and_memory_is_batched(setup,store,monkeypatch):
    service,current=setup;sid=historical_session(store)
    entries=[]
    for i in range(220):
        entries.append(dict(id=f'{i:064x}',learner_id=service.learner,task_id=sid,topic_id=None,local_id=f'item-{i}',
            original_session_id=sid,kind='arithmetic',signature='arithmetic-v1:add-subtract:20:50:complete-and-correct',
            at_ms=now()-1000+i,seconds=120,passed=True,disputed=False,time_valid=True,calibration_eligible=True,
            timing_basis='foreground-including-wait-v2',baseline_low=1,baseline_high=3,personal_low=1,personal_high=3,
            extra={'title':'特别匹配' if i==0 else '无关内容'}))
    with service.engine.begin() as db:db.execute(t.completions.insert(),entries)
    calls=[]
    def fake_embed(texts):
        calls.append(len(texts))
        return [[1.,0.] if '特别匹配' in text or text=='目标 领域 知识' else [0.,1.] for text in texts]
    monkeypatch.setattr(vectors,'embed',fake_embed)
    task=proposal(kind='arithmetic',goal='目标',domain='领域',topic='知识',totalUnits=100,maxNumber=20,operations='add-subtract')
    result=DurationService(service).retrieve(task,current['id'],now())
    assert [item['id'] for item in result]==['item-0']
    assert max(calls)<=128
    calls.clear();assert DurationService(service).retrieve(task,current['id'],now())[0]['id']=='item-0'
    assert calls==[1]  # Only the query is embedded on the second search.


@pytest.mark.skipif(not any(vectors.CACHE_DIR.rglob('*.onnx')),reason='本地模型尚未下载')
def test_real_model_vectors_are_persisted_reused_updated_and_removed(setup):
    service,current=setup;sid=current['id'];engine=service.engine;learner=service.learner
    query=vectors.embed(['如何重复执行一段代码？'])[0]
    item=(sid,0,'Python 的 for 循环可以反复执行代码。')
    first=vectors.cached_scores(engine,learner,'session-source',[item],query)[0]
    with engine.connect() as db:
        row=db.execute(sa.select(t.semantic_vectors).where(t.semantic_vectors.c.learner_id==learner)).mappings().one()
        assert len(row['vector'])==2048 and row['model']==vectors.MODEL_NAME
    original=vectors.embed
    try:
        vectors.embed=lambda texts: (_ for _ in ()).throw(AssertionError('cached source was re-embedded'))
        assert vectors.cached_scores(engine,learner,'session-source',[item],query)[0]==pytest.approx(first)
    finally:vectors.embed=original
    updated=vectors.cached_scores(engine,learner,'session-source',[(sid,0,'香蕉和苹果都是水果。')],query)[0]
    assert updated<first
    with engine.begin() as db:
        vectors.invalidate(db,learner,'session-source',sid)
        assert db.execute(sa.select(t.semantic_vectors.c.id).where(t.semantic_vectors.c.learner_id==learner)).first() is None


def test_deleted_history_is_pruned_and_never_returned(setup,store,monkeypatch):
    service,current=setup;sid=historical_session(store);record=seed_record(service,sid)
    monkeypatch.setattr(vectors,'embed',lambda texts:[[1.,0.] for _ in texts])
    assert DurationService(service).retrieve(proposal(),current['id'],now())
    with service.engine.begin() as db:
        db.execute(t.learning_records.delete().where(t.learning_records.c.id==record,t.learning_records.c.learner_id==service.learner))
    assert DurationService(service).retrieve(proposal(),current['id'],now())==[]
    from backend.chroma_index import client,index_path,collection_name
    collection=client(str(index_path())).get_collection(collection_name(service.engine,service.learner,'learning'))
    assert collection.count()==0
