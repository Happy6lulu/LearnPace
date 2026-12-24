"""Bounded request-local spans, shared by asyncio tasks and asyncio.to_thread.

Only explicitly constructed metadata is accepted; never pass prompts or responses.
Existing agent_runs event sinks remain supported and are strictly best effort.
"""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import hashlib
import inspect
import json
import logging
import threading
import time
import uuid

trace_sink = ContextVar('agent_trace_sink', default=None)
current_trace = ContextVar('agent_request_trace', default=None)
current_span = ContextVar('agent_current_span', default=None)
current_role = ContextVar('agent_current_role', default='main')
logger = logging.getLogger(__name__)


def error_info(error):
    """Do not stringify exceptions: provider bodies/SQL errors may contain secrets."""
    status = getattr(error, 'status_code', None)
    kind = type(error).__name__
    reason = ('cancelled' if isinstance(error, asyncio.CancelledError) else
              'timeout' if 'Timeout' in kind else
              'network_error' if kind in ('ConnectError', 'ReadError', 'RemoteProtocolError') else
              'invalid_response' if kind in ('ValidationError', 'ValueError', 'JSONDecodeError') else
              {403: 'permission_denied', 404: 'not_found', 409: 'state_conflict',
               422: 'invalid_request', 502: 'upstream_or_invalid_response',
               503: 'service_unavailable', 504: 'timeout'}.get(status, 'execution_failed'))
    return {'type': kind, 'statusCode': status, 'reason': reason}


def query_fingerprint(query):
    return {'sha256': hashlib.sha256(query.encode()).hexdigest(), 'characters': len(query)}


def token_usage(value=None):
    value = value if isinstance(value, dict) else {}
    def count(name):
        result = value.get(name)
        return result if type(result) is int and result >= 0 else None
    usage = {name: count(name) for name in ('prompt_tokens', 'completion_tokens', 'total_tokens')}
    usage['status'] = 'known' if all(v is not None for v in usage.values()) else 'unknown'
    return usage


class RequestTrace:
    def __init__(self):
        self.id = uuid.uuid4().hex
        self.spans = []
        self.store = None
        self.session_id = None
        self.dropped = 0
        self.lock = threading.Lock()


class Span:
    def __init__(self, name, **attributes):
        self.trace = current_trace.get()
        self.id = uuid.uuid4().hex
        self.row = {'spanId': self.id, 'parentSpanId': current_span.get(), 'name': name,
                    'agentRole': attributes.get('agentRole', current_role.get()),
                    'startedAt': time.time_ns() // 1000000, 'endedAt': None,
                    'durationMs': None, 'status': 'running', 'error': None, 'attributes': {}}
        self.started = time.perf_counter_ns()
        if self.trace:
            with self.trace.lock:
                if len(self.trace.spans) < 256:
                    self.trace.spans.append(self.row)
                else:
                    self.trace.dropped += 1
        self.update(**attributes)

    def update(self, **attributes):
        if not self.trace:
            return
        try:
            # Call sites use curated IDs, numbers and flags, never free-form model text.
            candidate = {**self.row['attributes'], **attributes}
            if len(json.dumps(candidate, allow_nan=False)) <= 32768:
                self.row['attributes'] = candidate
            else:
                self.row['attributes']['metadataTruncated'] = True
        except Exception:
            pass

    def fail(self, error):
        self.row['status'] = 'failed'
        self.row['error'] = error_info(error)


@contextmanager
def span(name, **attributes):
    item = Span(name, **attributes)
    parent = current_span.set(item.id)
    role = current_role.set(item.row['agentRole'])
    try:
        yield item
    except BaseException as error:
        item.fail(error)
        raise
    finally:
        item.row['endedAt'] = time.time_ns() // 1000000
        item.row['durationMs'] = (time.perf_counter_ns() - item.started) / 1000000
        if item.row['status'] == 'running':
            item.row['status'] = 'succeeded'
        current_role.reset(role)
        current_span.reset(parent)


def annotate(**attributes):
    trace = current_trace.get()
    if trace:
        identity = current_span.get()
        for row in reversed(trace.spans):
            if row['spanId'] == identity:
                item = object.__new__(Span)
                item.trace, item.row = trace, row
                item.update(**attributes)
                break


def traced(name, role=None):
    def decorate(function):
        def attributes(args):
            model_role = getattr(args[0], 'role', None) if args else None
            return {'agentRole': role or model_role or current_role.get()}
        if inspect.iscoroutinefunction(function):
            @wraps(function)
            async def asynchronous(*args, **kwargs):
                with span(name, **attributes(args)):
                    return await function(*args, **kwargs)
            return asynchronous
        @wraps(function)
        def synchronous(*args, **kwargs):
            with span(name, **attributes(args)):
                return function(*args, **kwargs)
        return synchronous
    return decorate


def record(kind, **data):
    sink = trace_sink.get()
    if sink:
        try:
            trace = current_trace.get()
            sink({'kind': kind, **data, **({'traceId': trace.id, 'spanId': current_span.get()} if trace else {})})
        except Exception:
            pass


def fail_request(error):
    trace = current_trace.get()
    if trace and trace.spans:
        trace.spans[0]['status'] = 'failed'
        trace.spans[0]['error'] = error_info(error)


class TraceMiddleware:
    """Pure ASGI: keep the context alive through streaming and producer cancellation."""
    def __init__(self, app, store_factory):
        self.app, self.store_factory = app, store_factory

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope.get('path') not in ('/api/chat', '/api/chat/stream', '/api/summarize'):
            return await self.app(scope, receive, send)
        trace = RequestTrace()
        scope.setdefault('state', {})['trace_id'] = trace.id
        token = current_trace.set(trace)
        try:
            with span('http.request', path=scope['path'], method=scope['method']) as root:
                async def traced_send(message):
                    if message['type'] == 'http.response.start':
                        message = dict(message)
                        message['headers'] = [*message.get('headers', []), (b'x-trace-id', trace.id.encode())]
                        root.update(httpStatus=message['status'])
                        if message['status'] >= 400:
                            from fastapi import HTTPException
                            root.fail(HTTPException(message['status']))
                    await send(message)
                try:
                    await self.app(scope, receive, traced_send)
                except BaseException as error:
                    root.fail(error)
                    raise
        finally:
            try:
                store = trace.store or self.store_factory()
                if store:
                    # A failed exporter never changes the business response.
                    export=asyncio.create_task(asyncio.to_thread(store.save, trace))
                    # A timed-out thread may fail later. Consume its exception without
                    # logging driver exception text through asyncio's default handler.
                    def consume(task):
                        if not task.cancelled():task.exception()
                    export.add_done_callback(consume)
                    await asyncio.wait_for(asyncio.shield(export), timeout=1)
            except BaseException:
                logger.warning('Trace persistence unavailable trace_id=%s', trace.id)
            current_trace.reset(token)
