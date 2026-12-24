"""Capture spans from existing HTTP trace integration tests without replacing storage."""
import json, os
from pathlib import Path
import pytest
from backend.trace_store import TraceStore
out=Path(os.environ.get('RELIABILITY_OUTPUT','data/test-runs/reliability-20261118-final'))
class Capture:
    def __init__(self): self.samples=[];self.results=[]
    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(self,item):
        original=TraceStore.save
        def capture(store,trace):
            value=original(store,trace)
            self.samples.append({'test':item.nodeid,'traceId':trace.id,'sessionId':trace.session_id,'spans':trace.spans,'droppedSpans':trace.dropped})
            return value
        TraceStore.save=capture
        try:yield
        finally:TraceStore.save=original
    def pytest_runtest_logreport(self,report):
        if report.when=='call' or (report.when=='setup' and report.outcome!='passed'):
            self.results.append({'nodeid':report.nodeid,'outcome':report.outcome,'reason':str(report.longrepr) if report.failed or report.skipped else None})
p=Capture(); code=pytest.main(['backend/test_agent_trace.py','-q','--basetemp='+str(out/'tmp-trace-capture-2'),'--tb=short'],plugins=[p])
(out/'trace-samples.json').write_text(json.dumps(p.samples,ensure_ascii=False,indent=2),encoding='utf-8')
(out/'trace-results.json').write_text(json.dumps(p.results,ensure_ascii=False,indent=2),encoding='utf-8')
raise SystemExit(code)
