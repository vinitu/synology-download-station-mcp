"""Shared HTTP runtime of the home MCP servers: tools, authentication, probes, metrics.

This file is identical in facts-mcp, mail-mcp, telegram-mcp, torrents-mcp,
synology-download-station-mcp and synology-file-station-mcp. Change every copy together.
"""
import functools
import hmac
import inspect
import json
import logging
import os
import threading
import time

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse, PlainTextResponse

LOG = logging.getLogger('mcp_runtime')
FULL, READ = 'full', 'read'
# 8 MiB files are sent as base64 inside JSON; the SDK default of 4 MiB would refuse them.
MAX_BODY = 12 * 1024 * 1024
MAX_READ_BODY = 256 * 1024


class Metrics:
    """Small Prometheus text exporter; it never records arguments, results or error texts."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls = {}
        self.seconds = {}
        self.dependencies = {}

    def call(self, tool, status, seconds):
        with self.lock:
            self.calls[tool, status] = self.calls.get((tool, status), 0) + 1
            self.seconds[tool] = self.seconds.get(tool, 0.0) + seconds

    def dependency(self, name, up):
        """Record the result of the latest real use of an external system."""
        with self.lock:
            last = self.dependencies.get(name, (False, 0.0))[1]
            self.dependencies[name] = (bool(up), time.time() if up else last)

    def render(self):
        with self.lock:
            lines = ['# TYPE mcp_tool_calls_total counter']
            lines += [f'mcp_tool_calls_total{{tool="{t}",status="{s}"}} {n}' for (t, s), n in sorted(self.calls.items())]
            lines.append('# TYPE mcp_tool_seconds_total counter')
            lines += [f'mcp_tool_seconds_total{{tool="{t}"}} {n:.3f}' for t, n in sorted(self.seconds.items())]
            lines.append('# TYPE mcp_dependency_up gauge')
            lines += [f'mcp_dependency_up{{dependency="{d}"}} {int(up)}' for d, (up, _) in sorted(self.dependencies.items())]
            lines.append('# TYPE mcp_dependency_last_success_timestamp_seconds gauge')
            lines += [f'mcp_dependency_last_success_timestamp_seconds{{dependency="{d}"}} {at:.0f}'
                      for d, (_, at) in sorted(self.dependencies.items())]
        return '\n'.join(lines) + '\n'


METRICS = Metrics()


class Server:
    """An MCPServer whose tools carry safety annotations, metrics and readable errors."""

    def __init__(self, name):
        self.mcp = MCPServer(name)
        self.read_tools = set()

    def tool(self, *, read=False, destructive=False, idempotent=False, open_world=True):
        """Register a tool. Plain functions run in worker threads, so they never block other calls.

        The original function is returned, so other code can call it directly.
        """
        if read and destructive:
            raise ValueError('A read-only tool cannot be destructive')
        annotations = ToolAnnotations(read_only_hint=read, destructive_hint=destructive,
                                      idempotent_hint=read or idempotent, open_world_hint=open_world)

        def decorate(fn):
            name = fn.__name__
            if inspect.iscoroutinefunction(fn):
                @functools.wraps(fn)
                async def wrapped(*args, **kwargs):
                    with _Track(name):
                        return await fn(*args, **kwargs)
            else:
                @functools.wraps(fn)
                def wrapped(*args, **kwargs):
                    with _Track(name):
                        return fn(*args, **kwargs)
            self.mcp.tool(annotations=annotations)(wrapped)
            if read:
                self.read_tools.add(name)
            return fn
        return decorate

    def app(self, tokens, ready=None):
        """Build the ASGI app. tokens() returns [(token, scope)]; ready() returns a bool."""
        app = self.mcp.streamable_http_app(stateless_http=True, json_response=True, host='0.0.0.0',
                                           max_request_body_size=MAX_BODY)
        app.add_middleware(Gate, tokens=tokens, read_tools=self.read_tools, ready=ready)
        return app


class _Track:
    def __init__(self, name):
        self.name = name

    def __enter__(self):
        self.started = time.monotonic()

    def __exit__(self, kind, exc, _traceback):
        METRICS.call(self.name, 'error' if kind else 'ok', time.monotonic() - self.started)
        if kind and issubclass(kind, (ValueError, RuntimeError)) and not issubclass(kind, ToolError):
            # The SDK hides the text of ordinary exceptions. Ours are written for the caller.
            raise ToolError(str(exc)) from exc


def env_tokens(*names):
    """Tokens with full access from the environment, plus optional read-only callers.

    MCP_READONLY_TOKENS_JSON is an object of {"caller name": "token"}.
    """
    def load():
        found = [(os.environ.get(name, ''), FULL) for name in names]
        found += [(token, READ) for token in json_tokens('MCP_READONLY_TOKENS_JSON')]
        return [(token, scope) for token, scope in found if token]
    return load


def json_tokens(name):
    raw = os.environ.get(name, '')
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if not isinstance(data, dict) or not all(isinstance(v, str) and len(v) >= 32 for v in data.values()):
        LOG.error('%s is not an object of tokens with at least 32 characters; it is ignored', name)
        return []
    return list(data.values())


class Gate:
    """Probes and metrics without a token; everything else needs one. No token configured: deny."""

    def __init__(self, app, tokens, read_tools=(), ready=None):
        self.app = app
        self.tokens = tokens
        self.read_tools = read_tools
        self.ready = ready

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        path = scope['path']
        if path == '/healthz':
            return await JSONResponse({'status': 'ok'})(scope, receive, send)
        if path == '/readyz':
            ok = self.ready is None or self.ready()
            return await JSONResponse({'status': 'ready' if ok else 'unavailable'},
                                      status_code=200 if ok else 503)(scope, receive, send)
        if path == '/metrics':
            return await PlainTextResponse(METRICS.render())(scope, receive, send)
        access = self.access(scope)
        if access is None:
            return await JSONResponse({'error': 'Unauthorized'}, status_code=401)(scope, receive, send)
        if access == READ and scope['method'] == 'POST':
            return await self.read_only(scope, receive, send)
        return await self.app(scope, receive, send)

    def access(self, scope):
        supplied = next((v for k, v in scope['headers'] if k == b'authorization'), b'')
        granted = None
        for token, level in self.tokens():
            if token and hmac.compare_digest(supplied, b'Bearer ' + token.encode()):
                granted = FULL if FULL in (level, granted) else level
        return granted

    async def read_only(self, scope, receive, send):
        body = b''
        while True:
            event = await receive()
            if event['type'] != 'http.request':
                return
            body += event.get('body', b'')
            if len(body) > MAX_READ_BODY:
                return await JSONResponse({'error': 'Request too large'}, status_code=413)(scope, receive, send)
            if not event.get('more_body'):
                break
        try:
            message = json.loads(body)
        except ValueError:
            message = None
        if not isinstance(message, dict):
            return await JSONResponse({'error': 'Expected one JSON-RPC message'}, status_code=400)(scope, receive, send)
        if message.get('method') == 'tools/call':
            params = message.get('params')
            name = params.get('name') if isinstance(params, dict) else None
            if name not in self.read_tools:
                return await JSONResponse({'jsonrpc': '2.0', 'id': message.get('id'), 'result': {
                    'content': [{'type': 'text', 'text': 'This caller has read-only access; the tool was not run.'}],
                    'isError': True}})(scope, receive, send)
        # Forward exactly what was checked, so duplicate JSON keys cannot be read differently later.
        checked = json.dumps(message).encode()
        headers = [(k, v) for k, v in scope['headers'] if k != b'content-length']
        headers.append((b'content-length', str(len(checked)).encode()))
        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {'type': 'http.request', 'body': checked, 'more_body': False}
            return await receive()
        return await self.app({**scope, 'headers': headers}, replay, send)


def serve(app, tokens):
    """Start only when at least one caller token exists: an empty Secret must never open the server."""
    if not tokens():
        raise SystemExit('No caller token is configured; refusing to start')
    uvicorn.run(app, host='0.0.0.0', port=int(os.getenv('PORT', '8000')), log_level='warning', access_log=False)
