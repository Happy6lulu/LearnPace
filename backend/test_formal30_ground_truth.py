"""Validate the user-confirmed snapshot without altering candidate data."""
import hashlib,json
from pathlib import Path

def test_confirmed_snapshot_matches_user_selection_and_candidate_evidence():
    root=Path('evals');selection_bytes=(root/'learning-quality-formal-review-selection.json').read_bytes()
    selection=json.loads(selection_bytes);data_bytes=(root/'learning-quality-candidates-v2.json').read_bytes()
    data=json.loads(data_bytes);truth=json.loads((root/'learning-quality-ground-truth-30.json').read_text(encoding='utf-8'))
    assert truth['selection_sha256']==hashlib.sha256(selection_bytes).hexdigest()
    assert truth['source_dataset_sha256']==selection['source_sha256']==hashlib.sha256(data_bytes).hexdigest()
    ids=selection['candidate_ids'];assert len(ids)==len(set(ids))==30
    assert [r['id'] for r in truth['cases']]==ids
    candidates={r['id']:r for r in data['cases']}
    assert len(data['cases'])==70 and all(r['human_review']['status']=='pending' for r in data['cases'])
    for r in truth['cases']:
        original=candidates[r['id']];review=r['review']
        assert review=={'status':'confirmed','reviewer':'用户','confirmed_date':'2026-11-19','source':'用户采纳 AI 辅助复核建议'}
        assert [c['met'] for c in r['criteria']]==[c['met'] for c in original['candidate_criteria']]
        assert [c['criterion'] for c in r['criteria']]==original['criteria']
        assert r['critical_error']==original['candidate_critical_error'] and r['expected_status']==original['candidate_expected_status']
    contested=next(r for r in truth['cases'] if r['id']=='V2-NEW-01')
    assert [c['met'] for c in contested['criteria']]==[True,False,True]
    assert contested['critical_error'] and contested['expected_status']=='needs-review'
