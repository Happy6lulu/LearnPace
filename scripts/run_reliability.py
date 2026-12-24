"""Run campaign and existing trace tests, retaining actual pytest outcomes."""
import json, os, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path
import pytest
from backend.db import database_url, make_engine
import sqlalchemy as sa

out=Path(os.environ.get('RELIABILITY_OUTPUT','data/test-runs/reliability-20261118-final'));out.mkdir(parents=True,exist_ok=True)
if (out/'evidence.jsonl').exists():
    raise SystemExit('Choose a fresh RELIABILITY_OUTPUT directory; existing evidence is immutable.')
os.environ['RELIABILITY_RUN_DIR']=str(out.resolve())
class Results:
    def __init__(self):self.rows=[]
    def pytest_runtest_logreport(self, report):
        if report.when=='call' or (report.when=='setup' and report.outcome!='passed'):
            self.rows.append({'nodeid':report.nodeid,'outcome':report.outcome,'duration_seconds':report.duration,'reason':str(report.longrepr) if report.failed or report.skipped else None})
plugin=Results()
meta={'commit':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),'started_utc':datetime.now(timezone.utc).isoformat(),'python':sys.version,'platform':sys.platform}
e=make_engine(database_url(True))
with e.connect() as c:meta['mysql_version']=c.execute(sa.text('select version()')).scalar()
e.dispose()
code=pytest.main(['backend/test_reliability_campaign.py','backend/test_agent_trace.py','-q','--basetemp='+str(out/'tmp-run2'),'--tb=short','--junitxml='+str(out/'junit.xml')],plugins=[plugin])
meta['finished_utc']=datetime.now(timezone.utc).isoformat();meta['exit_code']=code
(out/'results.json').write_text(json.dumps({'environment':meta,'tests':plugin.rows},ensure_ascii=False,indent=2),encoding='utf-8')
sys.exit(code)

