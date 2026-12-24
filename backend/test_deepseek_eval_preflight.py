import copy
from scripts.deepseek_eval_preflight import preflight,payload,metrics,DATA
import json

def test_preflight_is_offline_and_pending_cannot_count():
    p=preflight()
    assert len(p['cases'])==8 and p['live_calls']==0
    assert p['human_confirmed_dataset_count']==0
    assert all(v['denominator']==0 for v in p['formal_metrics'].values())
    assert p['temperature_enforced'] is True and p['cost_is_enforced_cap'] is False

def test_input_allowlist_does_not_expose_candidate_annotations():
    rows=json.loads(DATA.read_text(encoding='utf-8'))['cases']
    for row in rows:
        item=copy.deepcopy(row)
        for key in ('candidate_expected_status','reference_answer','category','candidate_criteria'):
            item[key]='SECRET_LABEL_SHOULD_NOT_APPEAR'
        actual=payload(item)
        assert set(actual)=={'question','criteria','reference','basis','hinted','answer'}
        assert 'SECRET_LABEL_SHOULD_NOT_APPEAR' not in json.dumps(actual,ensure_ascii=False)
        assert actual['reference']=='' and actual['hinted'] is False

def test_metrics_exclude_pending_and_use_confirmed_denominators():
    pending={'human_review':{'status':'pending','reviewer':None,'reviewed_at':None,'confirmed_status':None}}
    yes={'human_review':{'status':'confirmed','reviewer':'reviewer','reviewed_at':'2026-11-18','confirmed_status':'needs-review'}}
    r=metrics([{'case':pending,'final_status':'passed','raw_content_status':'passed'}, {'case':yes,'final_status':'needs-review','raw_content_status':'passed'}])
    assert r['agreement']=={'numerator':1,'denominator':1}
    assert r['false_pass']=={'numerator':0,'denominator':1}
    assert r['backend_interception']=={'numerator':1,'denominator':1}
