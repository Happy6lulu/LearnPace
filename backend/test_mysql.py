"""MySQL-only integration tests. Never drop schemas or unscoped application data."""
import copy
from concurrent.futures import ThreadPoolExecutor
import uuid
import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.dialects import mysql
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from backend.db import database_url,make_engine
from backend.db import schema as t
from backend.db.contracts import SaveRequest
from backend.db.store import ArchiveStore, key


def notebook():
    sid=str(uuid.uuid4()); topic='concept'; mid=str(uuid.uuid4()); eid=str(uuid.uuid4())
    r={'low':2,'high':6}
    current={'schema':2,'id':sid,'createdAt':1000,'title':'关系测试','source':'# 知识点\n测试原文','isSample':False,
      'messages':[{'id':mid,'role':'user','text':'我的回答','topicId':topic,'at':1100}],
      'topics':[{'id':topic,'title':'知识点','source':'测试原文','status':'verified','seconds':30,'base':4,'skipped':False,'hints':0,'evidenceIds':[eid]}],
      'currentTopic':0,'profile':{'evidence':[{'id':eid,'sessionId':sid,'messageId':mid,'topicId':topic,'kind':'mastery','text':'独立回答','at':1100,'disputed':False,'strength':'verified'}]},
      'baseline':r,'personalized':r,'estimateVersions':[{'id':str(uuid.uuid4()),'at':1000,'usedSeconds':0,'remaining':r,'reason':'原始预测','evidenceIds':[]}],
      'history':[{'id':str(uuid.uuid4()),'sessionId':sid,'topicId':topic,'title':'完成记录','seconds':30,'baseline':r,'personalized':r,'at':1200,'passed':True,'disputed':False,'evidenceIds':[eid]}],
      'calibrationIds':[],'active':False,'seconds':30,'pendingCheck':None,'corrections':[{'at':1300,'before':20,'after':30}]}
    return {'version':2,'current':current,'archive':[]}

@pytest.fixture
def engine():
    url=database_url(True)
    if not url: pytest.skip('未配置 TEST_DATABASE_URL，MySQL 集成测试未运行')
    parsed=make_url(url); dev=database_url()
    assert parsed.drivername=='mysql+pymysql' and parsed.database.endswith('_test')
    if dev:
        d=make_url(dev)
        assert (parsed.host,parsed.port or 3306,parsed.database)!=(d.host,d.port or 3306,d.database), '拒绝在开发库运行集成测试'
    config=Config('alembic.ini');config.attributes['database_url']=url
    command.upgrade(config,'head')
    e=make_engine(url)
    yield e
    e.dispose()

@pytest.fixture
def store(engine):
    learner='test-'+uuid.uuid4().hex
    service=ArchiveStore(engine,learner)
    yield service
    # Collect this test learner's exact rows before deletion, then delete in FK dependency order.
    with engine.begin() as db:
        sessions=list(db.execute(sa.select(t.conversations.c.id).where(t.conversations.c.learner_id==learner)).scalars())
        prediction_ids=list(db.execute(sa.select(t.predictions.c.id).where(t.predictions.c.task_id.in_(sessions))).scalars())
        topic_ids=list(db.execute(sa.select(t.topics.c.id).where(t.topics.c.task_id.in_(sessions))).scalars())
        version_ids=list(db.execute(sa.select(t.versions.c.id).where(t.versions.c.learner_id==learner)).scalars())
        for table in reversed(t.metadata.sorted_tables):
            if table is t.learners: condition=table.c.id==learner
            elif 'learner_id' in table.c: condition=table.c.learner_id==learner
            elif 'version_id' in table.c: condition=table.c.version_id.in_(version_ids)
            elif 'task_id' in table.c: condition=table.c.task_id.in_(sessions)
            elif 'conversation_id' in table.c: condition=table.c.conversation_id.in_(sessions)
            elif table is t.chunks: condition=table.c.topic_id.in_(topic_ids)
            elif table is t.prediction_basis: condition=table.c.prediction_id.in_(prediction_ids)
            else: continue
            db.execute(table.delete().where(condition))

def save(store,book,revision=0,op=None,mode='commit'):
    return store.save(SaveRequest(revision=revision,operationId=op or str(uuid.uuid4()),mode=mode,notebook=book))

def test_mysql_roundtrip_preserves_sources_evidence_forecasts_and_corrections(store):
    book=notebook();s=book['current']
    s['github']={'repo':'owner/repo','files':[{'repo':'owner/repo','path':'README.md','url':'https://github.com/owner/repo/blob/main/README.md','content':'原文','truncated':False}]}
    result=save(store,book)
    restored=store.read()
    assert result['revision']==restored['revision']==1
    actual=restored['notebook']['current']
    for k in ['messages','topics','estimateVersions','corrections','source','github']: assert actual[k]==s[k]
    assert actual['profile']==s['profile']
    assert actual['history'][0]['baseline']==s['history'][0]['baseline']
    assert actual['active'] is False
    assert store.qualified_history('learning',2000,30)==[] # old records not magically qualified

def test_retry_dedup_and_stale_rejection(store):
    b=notebook(); op=uuid.uuid4().hex
    first=save(store,b,op=op)
    assert save(store,b,op=op)==first
    with pytest.raises(HTTPException) as error: save(store,b)
    assert error.value.status_code==409
    changed=copy.deepcopy(b);changed['current']['title']='changed'
    with pytest.raises(HTTPException): save(store,changed,op=op)
    assert store.read()['revision']==1


def test_shared_profile_and_history_are_written_once_per_batch(store):
    b=notebook()
    for _ in range(8):
        archived=copy.deepcopy(b['current']);archived['id']=uuid.uuid4().hex;b['archive'].append(archived)
    statements=[]
    def record(_connection,_cursor,statement,_parameters,_context,_many):
        if statement.startswith(('INSERT INTO evidence','UPDATE evidence','INSERT INTO completions','UPDATE completions')):
            statements.append(statement.split(' ',3)[:3])
    sa.event.listen(store.engine,'before_cursor_execute',record)
    try:save(store,b)
    finally:sa.event.remove(store.engine,'before_cursor_execute',record)
    assert len(statements)==2  # One evidence row and one completion, not nine copies of each.
    actual=store.read()['notebook']
    assert len(actual['archive'])==8 and len(actual['current']['profile']['evidence'])==1
    assert len(actual['current']['history'])==1


def test_shared_dedup_preserves_ordered_updates_even_when_a_prior_value_reappears(store):
    b=notebook();original=b['current']['profile']['evidence'][0]['text']
    first=copy.deepcopy(b['current']);first['id']=uuid.uuid4().hex
    second=copy.deepcopy(b['current']);second['id']=uuid.uuid4().hex
    second['profile']['evidence'][0]['text']='中间版本'
    b['archive']=[first,second]
    save(store,b)
    assert store.read()['notebook']['current']['profile']['evidence'][0]['text']==original

def test_transaction_rolls_back_partial_write(store):
    b=notebook();b['current']['profile']['evidence'][0]['messageId']='missing'
    with pytest.raises(HTTPException): save(store,b)
    assert store.read()['notebook'] is None
    assert store.list_conversations(0,100)==[]

def test_import_deduplicates_and_does_not_overwrite_local_corrections(store):
    b=notebook();save(store,b,mode='import')
    old=copy.deepcopy(b);old['current']['seconds']=1
    result=save(store,old,revision=1,mode='import')
    assert result['added']==0
    assert store.read()['notebook']['current']['seconds']==30
    assert store.read()['notebook']['current']['corrections']==b['current']['corrections']

def test_stable_message_cursor_and_resource_ownership(store):
    b=notebook();s=b['current'];base=s['messages'][0]
    s['messages']=[{**base,'id':str(uuid.uuid4()),'text':str(i)} for i in range(6)]
    s['profile']['evidence'][0]['messageId']=s['messages'][0]['id']
    save(store,b)
    first=store.message_page(s['id'],-1,3); second=store.message_page(s['id'],first[-1]['ordinal'],3)
    assert [m['text'] for m in first+second]==list(map(str,range(6)))
    other=ArchiveStore(store.engine,'different-owner')
    with pytest.raises(HTTPException): other.message_page(s['id'],-1,10)
    assert other.qualified_history('learning',2000,20)==[]

def test_forecast_immutable_and_new_versions_preserved(store):
    b=notebook();save(store,b)
    modified=copy.deepcopy(b);modified['current']['estimateVersions'][0]['remaining']['low']=1
    with pytest.raises(HTTPException): save(store,modified,revision=1)
    b['current']['estimateVersions'].append({**b['current']['estimateVersions'][0],'id':str(uuid.uuid4()),'at':1400,'usedSeconds':30,'remaining':{'low':0,'high':1}})
    save(store,b,revision=1)
    assert len(store.read()['notebook']['current']['estimateVersions'])==2

def test_concurrent_writers_only_one_version_wins(store):
    b=notebook();save(store,b)
    def attempt(i):
        candidate=copy.deepcopy(b);candidate['current']['title']=str(i)
        try: return save(store,candidate,revision=1)['revision']
        except HTTPException as exc: return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool: result=list(pool.map(attempt,[1,2]))
    assert sorted(result)==[2,409]

def test_real_foreign_key_constraint(store):
    with pytest.raises(sa.exc.IntegrityError):
        with store.engine.begin() as db:
            db.execute(t.materials.insert().values(id=uuid.uuid4().hex,conversation_id=uuid.uuid4().hex,title='bad FK',content='no parent'))

def test_schema_compiles_for_mysql_without_any_notebook_blob():
    for table in t.metadata.sorted_tables:
        sql=str(sa.schema.CreateTable(table).compile(dialect=mysql.dialect()))
        assert 'CREATE TABLE' in sql
        assert 'notebook' not in table.c and 'payload' not in table.c
        assert len({c.name for c in table.constraints if c.name})==len([c for c in table.constraints if c.name])

def test_transition_from_free_goal_to_arithmetic_and_repeat_checkpoints(store):
    b=notebook();s=b['current'];s['source']='';s['topics'][0]['status']='unknown';s['topics'][0]['base']=0
    s['profile']['evidence']=[];s['history']=[];s['baseline']={'low':0,'high':0};s['personalized']={'low':0,'high':0}
    s['estimateVersions'][0]['remaining']={'low':0,'high':0}
    save(store,b)
    s['task']={'title':'口算','goal':'完成并订正','kind':'arithmetic','totalUnits':5,'maxNumber':20,'initialLow':1,'initialHigh':3}
    s['topics'][0]['id']='arithmetic-new';s['topics'][0]['status']='learning';s['topics'][0]['base']=2
    s['baseline']={'low':1,'high':3};s['personalized']={'low':1,'high':3}
    s['estimateVersions']=[{'id':uuid.uuid4().hex,'at':1400,'usedSeconds':30,'remaining':{'low':1,'high':3},'reason':'模型初估','evidenceIds':[]}]
    s['practice']={'completed':0,'correct':0,'firstCorrect':0,'pending':[{'id':'q1','expression':'1 + 2','answer':3,'correction':False}], 'mistakes':[],'lastSeconds':30,'measuredSeconds':0,'records':[]}
    save(store,b,revision=1);save(store,b,revision=2)
    actual=store.read()['notebook']['current']
    assert actual['practice']['pending']==s['practice']['pending']
    assert actual['topics'][0]['id']=='arithmetic-new'
    assert actual['estimateVersions']==s['estimateVersions']

def test_imported_legacy_records_stay_unqualified_after_later_commits(store):
    b=notebook();save(store,b,mode='import')
    read=store.read();assert read['notebook']['current']['history'][0]['calibrationEligible'] is False
    save(store,read['notebook'],revision=read['revision'])
    assert store.qualified_history('learning',3000,20)==[]

def test_history_filters_future_signatures_timing_and_other_learners(store):
    b=notebook();s=b['current'];h=s['history'][0]
    h.update(learnerId=store.learner,independent=True,timingKind='measured',timeValid=True,predictedAt=1000,taskSpec={'type':'concept','domain':'test','difficulty':'basic','completionStandard':'independent-80-v1','foundation':{'level':'unknown','evidence':'unknown'},'timingBasis':'session-elapsed-v1'},algorithmVersion='test-v1',signature='concept-v1')
    save(store,b)
    assert len(store.qualified_history('learning',1300,20,'concept-v1','session-elapsed-v1'))==1
    assert store.qualified_history('learning',1200,20,'concept-v1','session-elapsed-v1')==[]
    assert store.qualified_history('learning',1300,20,'different','session-elapsed-v1')==[]
    assert store.qualified_history('learning',1300,20,'concept-v1','arithmetic-answer-v1')==[]
    s['history'][0]['disputed']=True;save(store,b,revision=1)
    assert store.qualified_history('learning',2000,20)==[]

def test_archive_http_contract_and_pagination(store,monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app import create_app,Settings
    monkeypatch.setattr('backend.app.ArchiveStore',lambda _:store)
    with TestClient(create_app(Settings())) as client:
        b=notebook();command_body={'revision':0,'operationId':uuid.uuid4().hex,'notebook':b}
        assert client.post('/api/archive',json=command_body).status_code==200
        assert client.post('/api/archive',json=command_body).json()['revision']==1
        assert client.get('/api/archive').json()['notebook']['current']['id']==b['current']['id']
        assert len(client.get('/api/archive/conversations?limit=1').json()['items'])==1
        sid=b['current']['id']
        assert client.get(f'/api/archive/conversations/{sid}/messages?limit=1').json()['nextAfter']==0
        assert client.get('/api/archive/conversations?limit=10000').status_code==422
        assert client.post('/api/archive',json={**command_body,'learner_id':'pretend-auth'}).status_code==422
        assert client.post('/api/archive',json=command_body,headers={'origin':'https://untrusted.example'}).status_code==403

def test_complete_arithmetic_history_survives_a_new_conversation(store):
    b=notebook();s=b['current'];h=s['history'][0]
    s['task']={'title':'口算','goal':'完成5题并订正','kind':'arithmetic','totalUnits':5,'maxNumber':20,'initialLow':2,'initialHigh':6}
    s['practice']={'completed':5,'correct':5,'firstCorrect':5,'pending':[],'mistakes':[],'lastSeconds':0,'measuredSeconds':30,'records':[{'messageId':s['messages'][0]['id'],'count':5,'correct':5,'seconds':30}]}
    h.update(signature='arithmetic-v1:add-subtract:20:5:complete-and-correct',timedAttempts=5,totalAttempts=5,timeValid=True)
    save(store,b)
    assert len(store.qualified_history('arithmetic',2000,20))==1
    fresh=notebook();fresh['archive']=[store.read()['notebook']['current']]
    fresh['current']['history']=fresh['archive'][0]['history']
    fresh['current']['profile']=fresh['archive'][0]['profile']
    save(store,fresh,revision=1)
    assert len(store.qualified_history('arithmetic',2000,20))==1
    assert store.read()['notebook']['current']['history'][0]['calibrationEligible'] is True


def test_whole_task_arithmetic_clock_matches_screen_and_survives_shared_history(store):
    b=notebook();s=b['current'];h=s['history'][0];s['corrections']=[]
    s['seconds']=90
    s['studyTiming']={'basis':'foreground-including-wait-v2','effectiveSeconds':60,'waitingSeconds':20,
        'hiddenSeconds':30,'unclassifiedSeconds':0,'waiting':False,'hidden':False}
    s['task']={'title':'口算','goal':'完成5题并订正','kind':'arithmetic','totalUnits':5,'maxNumber':20,'initialLow':2,'initialHigh':6}
    s['practice']={'completed':5,'correct':5,'firstCorrect':5,'pending':[],'mistakes':[],
        'lastSeconds':0,'measuredSeconds':25,'records':[{'messageId':s['messages'][0]['id'],'count':5,'correct':5,'seconds':25}]}
    h.update(signature='arithmetic-v1:add-subtract:20:5:complete-and-correct',timedAttempts=5,totalAttempts=5,
        timeValid=True,seconds=60,algorithmVersion='foreground-including-wait-v2')
    save(store,b)
    assert store.qualified_history('arithmetic',2000,20)[0]['seconds']==60
    fresh=notebook();fresh['archive']=[store.read()['notebook']['current']]
    fresh['current']['history']=fresh['archive'][0]['history']
    fresh['current']['profile']=fresh['archive'][0]['profile']
    save(store,fresh,revision=1)
    with store.engine.connect() as db:
        row=db.execute(sa.select(t.completions).where(t.completions.c.learner_id==store.learner)).mappings().one()
    assert row['seconds']==60 and row['calibration_eligible']
    assert row['timing_basis']=='foreground-including-wait-v2'


def test_recovery_preserves_unsaved_time_without_overwriting_original(store):
    from backend.db.recovery import recovery_notebook
    b=notebook();save(store,b)
    local=copy.deepcopy(b);local['current']['seconds']=999
    recovered=recovery_notebook(local,store.learner)
    result=save(store,recovered,revision=1,mode='import')
    assert result['added']==1
    restored=store.read()['notebook']
    all_sessions=[restored['current'],*restored['archive']]
    assert next(s for s in all_sessions if s['id']==b['current']['id'])['seconds']==30
    assert next(s for s in all_sessions if s['id']==recovered['current']['id'])['seconds']==999
    assert save(store,recovered,revision=2,mode='import')['added']==0
