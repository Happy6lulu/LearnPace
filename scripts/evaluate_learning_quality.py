"""Offline campaign: fixed existing integration cases, real stores, zero paid calls."""
import ast
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
from datetime import datetime, timezone
import pytest

ROOT = Path(__file__).resolve().parents[1]

def build_cases():
    return json.loads((ROOT/'evals/learning-quality-workflows.json').read_text(encoding='utf-8'))

def summarize(cases, results):
    return {tag:{'numerator':sum(results.get(c['nodeid'],{}).get('outcome')=='passed' for c in cases if tag in c['metrics']), 'denominator':sum(tag in c['metrics'] for c in cases), 'definition':'Cases with every assertion passing / all preselected applicable cases (skipped included in denominator)'} for tag in ['workflow','remediation','illegal_transition','routing']}

class Capture:
    def __init__(self):self.results={}
    def pytest_runtest_logreport(self, report):
        if report.when=='call' or report.failed or report.skipped:
            self.results[report.nodeid]={'outcome':report.outcome,'stage':report.when,'seconds':report.duration,'details':str(report.longrepr) if report.longrepr else None}

def main():
    out=ROOT/'data/test-runs/eval-quality-20261118';out.mkdir(parents=True,exist_ok=True)
    cases=build_cases()
    (out/'manifest.json').write_text(json.dumps(cases,ensure_ascii=False,indent=2),encoding='utf-8')
    capture=Capture()
    # Retrieval quality is a separate eval: keep the original fixture source fixed.
    import backend.knowledge_research as research
    async def fixed_source(body, store, model, **kwargs):return body, []
    research.supplement = fixed_source
    import backend.knowledge_rag as rag
    rag.prepare_source = lambda body, *args, **kwargs: (body.source, {"status":"fixed_eval_source"})
    code=pytest.main([*[c['nodeid'] for c in cases],'-q','-p','no:cacheprovider',f'--basetemp={out}/tmp',f'--junitxml={out}/junit.xml'],plugins=[capture])
    from backend.agent_definitions import ASSESSOR_PROMPT
    report={'created_utc':datetime.now(timezone.utc).isoformat(),'git_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),'working_tree':subprocess.check_output(['git','status','--short'],cwd=ROOT,text=True),'python':sys.version,'platform':platform.platform(),'model':'mock; real MySQL and production business logic','prompt_version':'learning-memory-v5','assessor_prompt_sha256':hashlib.sha256(ASSESSOR_PROMPT.encode()).hexdigest(),'pytest_exit_code':code,'metrics':summarize(cases,capture.results),'cases':[{**c,**capture.results.get(c['nodeid'],{'outcome':'not-run'})} for c in cases],'real_model':{'status':'NOT_RUN: human review and paid-call authorization pending','agreement':None,'false_mastery':None,'false_nonmastery':None,'tokens':None,'cost':None}}
    (out/'results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report['metrics'],indent=2))
    return int(code) or int(any(r['outcome']!='passed' for r in report['cases']))

if __name__=='__main__':raise SystemExit(main())
