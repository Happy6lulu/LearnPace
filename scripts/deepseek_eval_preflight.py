"""Offline-only preflight for the proposed DeepSeek evaluation.

This script cannot create an HTTP client or call a model. Use the separately
controlled runner only after explicit authorization.
"""
import hashlib
import json
from pathlib import Path
from backend.agent_context import assessor_input
from backend.agent_definitions import ASSESSOR_PROMPT
from backend.agent_contracts import Evaluation
from backend.app import model_output_contract

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'evals/learning-quality-candidates-v2.json'
IDS=['V2-JUC-01','V2-JUC-02','V2-JUC-03','V2-JUC-04','V2-NEW-01','V2-NEW-02','V2-NEW-09','V2-NEW-21']
MODEL='deepseek-v4-pro'
TEMPERATURE=0
MAX_OUTPUT=3000
MAX_ATTEMPTS=2

def payload(row):
    # Check data comes from an isolated future server-owned check; no labels or
    # per-answer reference enter the model. hinted must be read from DB at runtime.
    check={'question':row['question'],'criteria':row['criteria'],'source_quote':'','hinted':False}
    return assessor_input(check,row['answer'])

def confirmed(row):
    r=row.get('human_review') or {}
    return (r.get('status')=='confirmed' and bool(r.get('reviewer')) and bool(r.get('reviewed_at'))
            and r.get('confirmed_status') in ('passed','needs-review','prompted'))

def metrics(rows):
    rows=[r for r in rows if confirmed(r['case']) and r.get('final_status') is not None]
    negative=[r for r in rows if r['case']['human_review']['confirmed_status']!='passed']
    intercepted=[r for r in rows if r.get('raw_content_status')=='passed']
    return {'agreement':{'numerator':sum(r['final_status']==r['case']['human_review']['confirmed_status'] for r in rows),'denominator':len(rows)},
      'false_pass':{'numerator':sum(r['final_status']=='passed' for r in negative),'denominator':len(negative)},
      'backend_interception':{'numerator':sum(r['final_status']!='passed' for r in intercepted),'denominator':len(intercepted)}}

def preflight():
    doc=json.loads(DATA.read_text(encoding='utf-8'))
    indexed={r['id']:r for r in doc['cases']}
    chosen=[indexed[i] for i in IDS]
    schema=json.dumps(model_output_contract(Evaluation),ensure_ascii=False,separators=(',',':'))
    # UTF-8 byte count is a conservative planning proxy, not provider tokenizer.
    inputs=[len((ASSESSOR_PROMPT+schema+json.dumps(payload(r),ensure_ascii=False)).encode('utf-8'))+1024 for r in chosen]
    input_ceiling=sum(inputs)*MAX_ATTEMPTS
    output_ceiling=len(chosen)*MAX_ATTEMPTS*MAX_OUTPUT
    return {'status':'OFFLINE_PREFLIGHT','dataset_version':doc['version'],'dataset_sha256':hashlib.sha256(DATA.read_bytes()).hexdigest(),
      'prompt_sha256':hashlib.sha256(ASSESSOR_PROMPT.encode()).hexdigest(),'prompt_version':'learning-memory-v5',
      'schema_sha256':hashlib.sha256(schema.encode()).hexdigest(),'model':MODEL,'model_alias_note':'Alias; provider version cannot be frozen by this script',
      'temperature':TEMPERATURE,'temperature_enforced':True,'max_tokens':MAX_OUTPUT,'max_attempts':MAX_ATTEMPTS,
      'smoke_ids':IDS,'cases':[{'id':r['id'],'knowledge_point':r['knowledge_point'],'category':r['category'],'human_review':r['human_review']['status'],'input_byte_budget_per_attempt':n} for r,n in zip(chosen,inputs)],
      'human_confirmed_dataset_count':sum(bool(confirmed(r)) for r in doc['cases']),
      'input_token_planning_proxy':input_ceiling,'output_token_limit':output_ceiling,
      'estimated_cost_usd_peak_cache_miss':round((input_ceiling*1.32+output_ceiling*3.96)/1_000_000,6),
      'cost_is_enforced_cap':False,'cost_note':'Planning estimate only, not a hard cap: provider tokenizer and provider-side hard spend limit are not controlled.',
      'pricing_url':'https://api-docs.deepseek.com/quick_start/pricing/','pricing_checked':'2026-11-18',
      'formal_metrics':metrics([]),'live_calls':0}

if __name__=='__main__':
    out=ROOT/'data/test-runs/deepseek-eval-preflight';out.mkdir(parents=True,exist_ok=True)
    (out/'preflight.json').write_text(json.dumps(preflight(),ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(preflight(),ensure_ascii=False,indent=2))
