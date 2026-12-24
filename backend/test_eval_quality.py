"""Additional adversarial model outputs through real supervisor and MySQL."""
import pytest
from fastapi import HTTPException
from backend.agent_contracts import Evaluation
from backend.test_learning_agents import setup
from backend.test_mysql import engine, store
from backend.test_learning_workflow import FlowModel, run

@pytest.mark.parametrize('attack', ['duplicate-index', 'critical-error'])
def test_adversarial_evaluation(setup, attack, monkeypatch):
    async def fixed_source(body, *args, **kwargs):return body, []
    monkeypatch.setattr("backend.knowledge_research.supplement", fixed_source)
    monkeypatch.setattr("backend.knowledge_rag.prepare_source", lambda body, *a, **k: (body.source, {"status":"fixed_eval_source"}))
    service, current = setup
    model = FlowModel()
    first = run(service, current, model)
    original = model.complete
    async def complete(messages, schema):
        result = await original(messages, schema)
        if schema is Evaluation:
            if attack == 'duplicate-index':
                result.items.append(result.items[0].model_copy())
            else:
                result.criticalError = True
        return result
    model.complete = complete
    if attack == 'duplicate-index':
        with pytest.raises(HTTPException, match='评估要点不完整'):
            run(service, current, model, '比较', first.check.model_dump())
        # Retrying the same outstanding check proves it was not advanced or completed.
        model.complete = original
        result = run(service, current, model, '比较', first.check.model_dump())
        assert result.learningFlow.current == 1
    else:
        result = run(service, current, model, '比较', first.check.model_dump())
        assert result.assessment.status == 'needs-review'
        assert result.learningFlow.current == 0
        assert result.learningFlow.steps[0].status == 'active'
        assert result.check.id != first.check.id


def test_campaign_manifest_and_pending_ground_truth():
    import json
    from pathlib import Path
    from scripts.evaluate_learning_quality import build_cases, summarize
    cases = build_cases()
    assert len(cases) == len({c['nodeid'] for c in cases}) == 40
    assert all(c['expected_assertions'] or c['expected_exceptions'] for c in cases)
    results = {cases[0]['nodeid']:{'outcome':'passed'}}
    assert summarize(cases, results)['workflow']['numerator'] == 1
    assert summarize(cases, results)['workflow']['denominator'] == 40
    assert summarize(cases, {})['workflow']['numerator'] == 0
    rows = json.loads(Path('evals/learning-quality-candidates.json').read_text(encoding='utf-8'))['cases']
    assert len(rows) == len({r['id'] for r in rows}) == 40
    assert all(r['human_review']['status'] == 'pending' for r in rows)
    assert all(len(r['criteria']) == 2 and r['authority_url'].startswith('https://docs.oracle.com/') for r in rows)
