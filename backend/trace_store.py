"""Best-effort diagnostic persistence, separate from authoritative execution leases."""
import sqlalchemy as sa
from fastapi import HTTPException
from backend.db import DEFAULT_LEARNER, schema as t
from backend.agent_trace import current_trace


class TraceStore:
    def __init__(self, engine, learner=DEFAULT_LEARNER):
        self.engine, self.learner = engine, learner

    def save(self, trace):
        root = trace.spans[0]
        with self.engine.begin() as db:
            db.execute(t.agent_traces.insert().values(id=trace.id, learner_id=self.learner,
                conversation_id=trace.session_id, started_ms=root['startedAt'],
                ended_ms=root['endedAt'], status=root['status'],
                data={'traceId': trace.id, 'sessionId': trace.session_id, 'spans': trace.spans,
                      'droppedSpans': trace.dropped}))

    def read(self, trace_id):
        with self.engine.connect() as db:
            row = db.execute(sa.select(t.agent_traces).where(t.agent_traces.c.id == trace_id,
                t.agent_traces.c.learner_id == self.learner)).mappings().first()
            if not row:
                raise HTTPException(404, 'Trace 不存在或无权访问。')
            if row['conversation_id']:
                # Deleted/reassigned sessions must not leave readable orphan diagnostics.
                owned = db.execute(sa.select(t.conversations.c.id).where(
                    t.conversations.c.id == row['conversation_id'], t.conversations.c.learner_id == self.learner)).first()
                if not owned:
                    raise HTTPException(404, 'Trace 不存在或无权访问。')
        result = dict(row['data'])
        spans = result['spans']
        children = {}
        for item in spans:
            children.setdefault(item['parentSpanId'], []).append(item)
        def tree(item):
            return {**item, 'children': [tree(child) for child in children.get(item['spanId'], [])]}
        result['tree'] = [tree(item) for item in children.get(None, [])]
        result['status'] = row['status']
        forecast_ids = [item['attributes']['forecastId'] for item in spans if 'forecastId' in item['attributes']]
        result['forecasts'] = []
        if row['conversation_id'] and forecast_ids:
            with self.engine.connect() as db:
                forecasts = db.execute(sa.select(t.duration_forecasts.c.id,t.duration_forecasts.c.result).where(
                    t.duration_forecasts.c.learner_id==self.learner,
                    t.duration_forecasts.c.conversation_id==row['conversation_id'],
                    t.duration_forecasts.c.id.in_(forecast_ids)))
                # Read existing user-visible forecast explanations; do not copy prompts or reasoning into traces.
                result['forecasts'] = [{'id':item.id,**{k:v for k,v in item.result.items() if k in (
                    'low','high','sampleCount','sampleIds','basis','timingBasis','algorithmVersion','reason','uncertainty')}} for item in forecasts]
        return result

    def list(self,sid,limit):
        with self.engine.connect() as db:
            return [dict(row) for row in db.execute(sa.select(t.agent_traces.c.id,
                t.agent_traces.c.started_ms,t.agent_traces.c.ended_ms,t.agent_traces.c.status).where(
                t.agent_traces.c.learner_id==self.learner,t.agent_traces.c.conversation_id==sid).order_by(
                t.agent_traces.c.started_ms.desc(),t.agent_traces.c.id).limit(limit)).mappings()]


def bind_trace(agents, sid=None):
    """Caller has already checked session ownership using this server-owned principal."""
    trace = current_trace.get()
    if trace:
        trace.store = TraceStore(agents.engine, agents.learner)
        trace.session_id = sid


def default_trace_store(app):
    engine=getattr(app.state,'archive_engine',None)
    return TraceStore(engine) if engine is not None else None
