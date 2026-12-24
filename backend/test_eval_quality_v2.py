"""V2 input isolation and trusted hint history, without network calls."""
import asyncio
import copy
import hashlib
import json
from pathlib import Path
import pytest
import sqlalchemy as sa
from backend.agent_contracts import CheckDraft, Evaluation
from backend.agent_context import assessor_input
from backend.app import ChatReply, PlanReply
from backend.learning_agents import LearningAgents
from backend.teaching_graph import compact_body
from backend.test_learning_agents import setup, request, Model
from backend.test_mysql import engine, store
from backend.db import schema as t
from scripts.build_learning_quality_v2 import build, BASE

DATA=build()
HISTORY=[r for r in DATA['cases'] if r['hinted']]


def test_v1_immutable_and_v2_reproducible():
    import subprocess
    frozen=subprocess.check_output(['git','show','22fc691:evals/learning-quality-candidates.json'])
    # Git and working-tree may use different newline conventions.
    assert json.loads(frozen)==json.loads(BASE.read_text(encoding='utf-8'))
    assert DATA['v1_sha256']==hashlib.sha256(BASE.read_bytes()).hexdigest()
    saved=json.loads(Path('evals/learning-quality-candidates-v2.json').read_text(encoding='utf-8'))
    assert saved==DATA
    assert len(DATA['cases'])==70
    assert len({r['id'] for r in DATA['cases']})==70
    assert len({r['knowledge_point'] for r in DATA['cases']})==10
    for r in DATA['cases']:
        assert r['human_review']['status']=='pending'
        assert [x['index'] for x in r['candidate_criteria']]==list(range(len(r['criteria'])))
        met=[x['met'] for x in r['candidate_criteria']]
        if r['category']=='partial':assert any(met) and not all(met)
        if r['category']=='wrong':assert not any(met)
        if r['candidate_expected_status'] in ('passed','prompted'):assert all(met) and not r['candidate_critical_error']
        if r['hinted']:assert r['history'] and r['hint_provenance']=='replay_server_check'


def test_assessor_allowlist_excludes_labels_and_references_from_candidates():
    for row in DATA['cases']:
        poisoned={**row,'source_quote':'','hinted':False,'category':'LEAK_CATEGORY','candidate_expected_status':'LEAK_EXPECTED','reference_answer':'LEAK_ANSWER','human_review':{'status':'LEAK_REVIEW'}}
        actual=assessor_input(poisoned,row['answer'])
        assert set(actual)=={'question','criteria','reference','basis','hinted','answer'}
        assert 'LEAK_' not in json.dumps(actual)
        assert actual['reference']==''


@pytest.mark.parametrize('row',HISTORY,ids=lambda r:r['id'])
@pytest.mark.parametrize('replay_hint',[True,False],ids=['persisted-hint-client-false','no-hint-client-true'])
def test_real_assessor_uses_saved_hint_and_has_no_label_leak(setup,monkeypatch,row,replay_hint):
    service,current=setup
    async def fixed_source(body,*args,**kwargs):return body,[]
    monkeypatch.setattr('backend.knowledge_research.supplement',fixed_source)
    monkeypatch.setattr('backend.knowledge_rag.prepare_source',lambda body,*a,**k:(body.source,{}))
    body=compact_body(request(current,row['answer']))
    source_hash=body.context['sourceHash']
    check=service.create_check(current['id'],'concept',source_hash,CheckDraft(question=row['question'],criteria=row['criteria']))
    seen=[]
    active_check=[check]
    class CapturingModel(Model):
        async def complete(self,messages,schema):
            assert schema is Evaluation
            payload=json.loads(messages[-1]['content']);seen.append(copy.deepcopy(payload))
            assert set(payload)=={'question','criteria','reference','basis','hinted','answer'}
            assert payload['hinted'] is replay_hint
            assert payload['reference']==''  # no per-answer reference/annotation fed to worker
            assert payload['answer']==row['answer']
            return Evaluation(items=[{'index':i,'met':True,'quote':row['answer'],'reason':'mock正确内容'} for i in range(len(row['criteria']))],criticalError=False,feedback='mock')
    async def teacher(_):return ChatReply(reply=row['history'][1]['content'])
    async def execute():
        agents=LearningAgents(CapturingModel(),service,teacher,ChatReply,PlanReply)
        if replay_hint:
            hinted=await agents.run(request(current,row['history'][0]['content'],check))
            assert hinted.check.id==check['id'] and hinted.check.hinted
            assert row['history'][1]['content'] in hinted.reply
        # Deliberately lie in the client field in both directions.
        result=await agents.run(request(current,row['answer'],{**check,'hinted':not replay_hint}))
        assert result.assessment.status==('prompted' if replay_hint else 'passed')
        assert all(x.met for x in result.assessment.items)
        with service.engine.connect() as db:
            saved=db.execute(sa.select(t.agent_checks).where(t.agent_checks.c.id==active_check[0]['id'])).mappings().one()
        assert saved['hinted'] is replay_hint
        assert saved['result']['status']==result.assessment.status
        assert len(seen)==1
    asyncio.run(execute())
