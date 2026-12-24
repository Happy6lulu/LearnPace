import asyncio
import copy
import json
import uuid
import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from backend.context_memory import ContextMemory,MemorySettings,LearningSummary
from backend.agent_store import AgentStore
from backend.test_mysql import engine,store,notebook,save
from backend.test_learning_agents import request,setup
from backend.db import schema as t


class RedisWindow:
    def __init__(self):self.values={};self.calls=[]
    def lrange(self,key,start,end):self.calls.append('lrange');return self.values.get(key,[])
    def pipeline(self,transaction=True):self.calls.append('transaction');return self
    def delete(self,key):self.values.pop(key,None);return self
    def rpush(self,key,*items):self.values.setdefault(key,[]).extend(items);return self
    def ltrim(self,key,start,end):self.calls.append('ltrim');self.values[key]=self.values.get(key,[])[start:];return self
    def expire(self,key,ttl):self.calls.append(('expire',ttl));return self
    def execute(self):return []


class SummaryModel:
    def __init__(self,fail=False):self.calls=[];self.fail=fail
    async def complete(self,messages,schema):
        self.calls.append(messages)
        if self.fail:raise HTTPException(502,'摘要模型暂不可用')
        assert schema is LearningSummary
        return LearningSummary(goal='Python',progress=['接触过条件判断'],understanding=['用户自述会变量，尚待验证'],confusions=['比较条件仍有困惑'],pendingTasks=['完成当前独立检查'])


def seed(store,count=10,size=2000):
    book=notebook();session=book['current'];original=session['messages'][0]['id']
    session['messages']=[{'id':original if i==0 else uuid.uuid4().hex,'role':'user' if i%2==0 else 'assistant',
        'text':f'第{i}条学习记录'+('原' * size),'topicId':'concept','at':1000+i} for i in range(count)]
    save(store,book)
    return session


def test_redis_window_summary_coverage_and_full_raw_answer_survive(store):
    current=seed(store);redis=RedisWindow();model=SummaryModel()
    memory=ContextMemory(AgentStore(store.engine,store.learner),model,MemorySettings(window=4,budget=12000,token_budget=72000,summary_tokens=72000),redis)
    raw='当前原始答案，不能只用摘要代替。'
    prepared=asyncio.run(memory.assemble(request(current,raw)))
    assert len(redis.values[memory.cache_key(current['id'])])==4 and 'ltrim' in redis.calls
    assert prepared.context['learningSummary']['coveredThrough']==5
    assert prepared.context['contextInfo']['recentFrom']==6 and prepared.context['contextInfo']['omittedUncovered']==0
    assert prepared.messages[-1].content==raw and len(prepared.messages)==5
    sent=json.loads(model.calls[0][-1]['content'])
    assert [message['ordinal'] for message in sent['messages']]==list(range(6))
    assert raw not in model.calls[0][-1]['content']
    with store.engine.connect() as db:
        assert db.execute(sa.select(sa.func.count()).select_from(t.messages).where(t.messages.c.conversation_id==current['id'])).scalar_one()==10
    # Redis loss / a new manager recovers the exact window and durable summary from MySQL.
    redis.values.clear()
    again=asyncio.run(memory.assemble(request(current,raw)))
    assert again.context['learningSummary']==prepared.context['learningSummary']
    assert [message.content for message in again.messages]==[message.content for message in prepared.messages]
    assert len(model.calls)==1


def test_summary_advances_only_over_new_older_messages_without_overlap(store):
    current=seed(store);model=SummaryModel();memory=ContextMemory(AgentStore(store.engine,store.learner),model,MemorySettings(window=4,budget=12000,token_budget=72000,summary_tokens=72000),RedisWindow())
    asyncio.run(memory.assemble(request(current)))
    remote=store.read();book=remote['notebook']
    for index in range(10,12):book['current']['messages'].append({'id':uuid.uuid4().hex,'role':'user','text':'后续学习'*500,'topicId':'concept','at':2000+index})
    save(store,book,remote['revision'])
    prepared=asyncio.run(memory.assemble(request(current)))
    assert prepared.context['learningSummary']['coveredThrough']==7
    assert prepared.context['contextInfo']['recentFrom']==8
    assert [message['ordinal'] for message in json.loads(model.calls[-1][-1]['content'])['messages']]==[6,7]


def test_redis_and_llm_failure_fall_back_without_modifying_raw_data(store):
    class Offline(RedisWindow):
        def lrange(self,*args):raise ConnectionError('offline')
    current=seed(store);model=SummaryModel(fail=True)
    memory=ContextMemory(AgentStore(store.engine,store.learner),model,MemorySettings(window=4,budget=12000,token_budget=72000,summary_tokens=72000),Offline())
    prepared=asyncio.run(memory.assemble(request(current,'保留原始答案')))
    assert prepared.context['contextInfo']['recentStorage']=='mysql-fallback'
    assert prepared.context['contextInfo']['summaryStatus']=='failed-raw-preserved'
    assert prepared.context['contextInfo']['omittedUncovered']>0
    assert prepared.messages[-1].content=='保留原始答案'
    assert 'learningSummary' not in prepared.context
    with store.engine.connect() as db:
        assert db.execute(sa.select(sa.func.count()).select_from(t.context_summaries).where(t.context_summaries.c.conversation_id==current['id'])).scalar_one()==0
        assert db.execute(sa.select(sa.func.count()).select_from(t.messages).where(t.messages.c.conversation_id==current['id'])).scalar_one()==10


def test_cache_keys_and_reads_enforce_learner_and_database_scope(store):
    current=seed(store,count=4,size=50);redis=RedisWindow();service=AgentStore(store.engine,store.learner)
    own=ContextMemory(service,SummaryModel(),MemorySettings(window=2),redis)
    foreign=ContextMemory(AgentStore(store.engine,'foreign-user'),SummaryModel(),MemorySettings(window=2),redis)
    assert own.cache_key(current['id'])!=foreign.cache_key(current['id'])
    asyncio.run(own.assemble(request(current)));count=len(redis.calls)
    with pytest.raises(HTTPException):asyncio.run(foreign.assemble(request(current)))
    assert len(redis.calls)==count  # Ownership is checked before touching Redis.
    redis.values[own.cache_key(current['id'])]=['broken json']
    result=asyncio.run(own.assemble(request(current)))
    assert result.messages[-1].role=='user' and len(redis.values[own.cache_key(current['id'])])==2


def test_prerequisite_return_point_is_independent_of_llm_summary(setup,store,monkeypatch):
    from backend.test_learning_workflow import FlowModel,run
    monkeypatch.setenv('REDIS_URL','');monkeypatch.setenv('CONTEXT_WINDOW_MESSAGES','2');monkeypatch.setenv('CONTEXT_SUMMARY_TRIGGER_RATIO','.2')
    class SummarizedModel(FlowModel):
        async def complete(self,messages,schema):
            if schema is LearningSummary:return LearningSummary(goal='历史摘要',progress=[],understanding=[],confusions=[],pendingTasks=['错误的摘要不能覆盖真实流程'])
            return await super().complete(messages,schema)
    service,current=setup;model=SummarizedModel();first=run(service,current,model)
    remote=store.read();book=remote['notebook']
    for i in range(10):book['current']['messages'].append({'id':uuid.uuid4().hex,'role':'user','text':'学习历史'*700,'topicId':first.check.topicId,'at':3000+i})
    save(store,book,remote['revision'])
    model.mode='gap';model.gap_quote='变量尚未学过'
    repair=run(service,current,model,model.gap_quote,first.check.model_dump())
    assert repair.learningFlow.returnTo.steps[0].id==first.learningFlow.steps[0].id
    model.mode='pass'
    back=run(service,current,model,'比较',repair.check.model_dump())
    assert back.learningFlow.returnTo is None and back.learningFlow.steps[0].id==first.learningFlow.steps[0].id
    with store.engine.connect() as db:
        assert db.execute(sa.select(t.context_summaries.c.covered_through).where(t.context_summaries.c.conversation_id==current['id'])).scalar_one()>=0


def test_summary_coverage_corruption_rebuilds_from_original_records(store):
    current=seed(store);model=SummaryModel();memory=ContextMemory(AgentStore(store.engine,store.learner),model,MemorySettings(window=4,budget=12000,token_budget=72000,summary_tokens=72000),RedisWindow())
    asyncio.run(memory.assemble(request(current)))
    with store.engine.begin() as db:
        db.execute(t.context_summaries.update().where(t.context_summaries.c.conversation_id==current['id']).values(source_digest='invalid'))
    rebuilt=asyncio.run(memory.assemble(request(current)))
    assert len(model.calls)==2 and rebuilt.context['learningSummary']['coveredThrough']==5
    assert json.loads(model.calls[-1][-1]['content'])['previous'] is None


def test_role_contexts_receive_only_their_required_memory_fields(store):
    from backend.agent_context import planner_input,teacher_input,forecaster_input,assessor_input
    current=seed(store);memory=ContextMemory(AgentStore(store.engine,store.learner),SummaryModel(),MemorySettings(window=4,budget=12000,token_budget=72000,summary_tokens=72000),RedisWindow())
    prepared=asyncio.run(memory.assemble(request(current,'完整当前答案')))
    prepared.context['durationForecast']={'low':1,'high':3,'sampleCount':2,'basis':'personal-history','reason':'合格样本','sampleIds':['private-id']}
    assert 'learningSummary' in planner_input(prepared) and 'sampleIds' not in planner_input(prepared)['durationForecast']
    teacher=teacher_input(prepared)
    assert teacher.messages[-1].content=='完整当前答案' and 'contextInfo' not in teacher.context
    prediction=forecaster_input(prepared)
    assert 'messages' not in prediction and 'learningReferences' not in prediction
    assessor=assessor_input({'question':'当前原题','criteria':['原评分标准'],'source_quote':'原文','hinted':False},'完整当前答案')
    assert 'learningSummary' not in assessor and assessor['criteria']==['原评分标准'] and assessor['answer']=='完整当前答案'


@pytest.mark.skipif(not __import__('os').environ.get('REDIS_TEST_URL'),reason='未配置真实隔离Redis测试地址')
def test_real_redis_window_roundtrip(store):
    from redis import Redis
    import os
    redis=Redis.from_url(os.environ['REDIS_TEST_URL'],decode_responses=True,socket_connect_timeout=1,socket_timeout=1)
    current=seed(store,count=6,size=30);memory=ContextMemory(AgentStore(store.engine,store.learner),SummaryModel(),MemorySettings(window=3),redis)
    cache_key=memory.cache_key(current['id'])
    try:
        result=asyncio.run(memory.assemble(request(current)))
        assert result.context['contextInfo']['recentStorage']=='redis'
        assert redis.llen(cache_key)==3 and redis.ttl(cache_key)>0
        redis.delete(cache_key)
        asyncio.run(memory.assemble(request(current)))
        assert redis.llen(cache_key)==3
    finally:redis.delete(cache_key);redis.close()


def test_token_threshold_checkpoint_and_version_cas(store):
    current=seed(store,count=8,size=100)
    service=AgentStore(store.engine,store.learner)
    class CheckpointModel(SummaryModel):
        async def complete(self,messages,schema):
            with store.engine.connect() as db:
                checkpoint=db.execute(sa.select(t.learning_checkpoints.c.state).where(
                    t.learning_checkpoints.c.conversation_id==current['id'])).scalar_one()
                assert 'learningFlow' in checkpoint and 'checks' in checkpoint
            return await super().complete(messages,schema)
    memory=ContextMemory(service,CheckpointModel(),MemorySettings(window=2,token_budget=1500),RedisWindow())
    prepared=asyncio.run(memory.assemble(request(current)))
    assert prepared.context['learningSummary']['version']==1
    assert prepared.context['contextInfo']['budgetTokens']==1500
    recent,older,previous=memory.read(current['id'])
    # A correction at the same covered ordinal must invalidate a stale writer.
    with store.engine.begin() as db:
        db.execute(t.context_summaries.update().where(t.context_summaries.c.conversation_id==current['id']).values(version=2))
    content=LearningSummary(goal='stale',progress=[],understanding=[],confusions=[],pendingTasks=[])
    assert memory.save_summary(current['id'],previous,[recent[0]],content) is None


def test_summary_rejects_changed_batch_and_gapped_range(store):
    current=seed(store,count=6,size=20)
    memory=ContextMemory(AgentStore(store.engine,store.learner),SummaryModel(),MemorySettings(window=2),RedisWindow())
    recent,older,previous=memory.read(current['id'])
    content=LearningSummary(goal='test',progress=[],understanding=[],confusions=[],pendingTasks=[])
    assert memory.save_summary(current['id'],None,older[1:],content) is None
    changed=copy.deepcopy(older);changed[0]['text']='changed during generation'
    assert memory.save_summary(current['id'],None,changed,content) is None
    assert memory.save_summary(current['id'],None,older,content)['version']==1


def test_utf8_token_upper_bound():
    from backend.context_memory import token_count
    assert token_count('abc')==3
    assert token_count('学习')==6


def test_checkpoint_failure_prevents_lossy_compression(store,monkeypatch):
    current=seed(store)
    model=SummaryModel()
    memory=ContextMemory(AgentStore(store.engine,store.learner),model,
        MemorySettings(window=4,budget=12000,token_budget=72000,summary_tokens=72000),RedisWindow())
    def unavailable(sid):raise RuntimeError('checkpoint unavailable')
    monkeypatch.setattr(memory,'checkpoint',unavailable)
    result=asyncio.run(memory.assemble(request(current,'preserve current answer')))
    assert model.calls==[]
    assert result.context['contextInfo']['summaryStatus']=='failed-raw-preserved'
    assert result.messages[-1].content=='preserve current answer'
    assert 'learningSummary' not in result.context
