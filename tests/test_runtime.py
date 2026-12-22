"""Tests of the shared runtime; identical in every MCP server repository."""
import functools
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mcp_runtime as runtime

FULL_TOKEN, READ_TOKEN = 'f' * 40, 'r' * 40


def build():
    server = runtime.Server('test')
    release = threading.Event()
    calls = []

    @server.tool(read=True)
    def look() -> dict:
        """Read."""
        return {'seen': True}

    @server.tool(read=True)
    def slow() -> dict:
        """Block a worker thread."""
        return {'released': release.wait(5)}

    @server.tool(destructive=True)
    def change() -> dict:
        """Write."""
        calls.append(1)
        return {'changed': True}

    @server.tool(read=True)
    def explain() -> dict:
        """Fail with advice."""
        raise ValueError('Search again')

    @server.tool(read=True)
    def crash() -> dict:
        """Fail unexpectedly."""
        raise KeyError('internal detail')
    return server, release, calls


def running(test):
    """Run a test inside the app lifespan; both must live in the same task."""
    @functools.wraps(test)
    async def inner(self):
        async with self.app.router.lifespan_context(self.app), httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=self.app), base_url='http://test') as self.http:
            await test(self)
    return inner


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.server, self.release, self.calls = build()
        self.addCleanup(self.release.set)
        self.ready = True
        env = patch.dict(os.environ, {'T': FULL_TOKEN, 'MCP_READONLY_TOKENS_JSON': '{"reader":"%s"}' % READ_TOKEN})
        env.start()
        self.addCleanup(env.stop)
        self.app = self.server.app(runtime.env_tokens('T'), lambda: self.ready)

    async def rpc(self, method, params=None, token=FULL_TOKEN, **kwargs):
        body = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}
        return await self.http.post('/mcp', headers={'authorization': 'Bearer ' + token,
                                    'accept': 'application/json, text/event-stream'}, json=body, **kwargs)

    async def call(self, name, token=FULL_TOKEN):
        response = await self.rpc('tools/call', {'name': name, 'arguments': {}}, token)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['result']

    @running
    async def test_blocking_tool_does_not_block_health(self):
        import asyncio
        task = asyncio.create_task(self.call('slow'))
        await asyncio.sleep(0.1)
        response = await asyncio.wait_for(self.http.get('/healthz'), 1)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(task.done())
        self.release.set()
        self.assertFalse((await task).get('isError'))

    @running
    async def test_missing_or_wrong_token_is_refused(self):
        self.assertEqual((await self.http.post('/mcp', json={})).status_code, 401)
        self.assertEqual((await self.rpc('tools/list', token='x' * 40)).status_code, 401)
        with patch.dict(os.environ, {'T': '', 'MCP_READONLY_TOKENS_JSON': ''}):
            self.assertEqual((await self.rpc('tools/list', token='')).status_code, 401)
            with self.assertRaises(SystemExit):
                runtime.serve(self.app, runtime.env_tokens('T'))

    @running
    async def test_read_only_caller_cannot_write(self):
        self.assertFalse((await self.call('look', READ_TOKEN)).get('isError'))
        self.assertTrue((await self.call('change', READ_TOKEN))['isError'])
        self.assertEqual(self.calls, [])
        self.assertFalse((await self.call('change')).get('isError'))
        self.assertEqual(self.calls, [1])
        headers = {'authorization': 'Bearer ' + READ_TOKEN, 'accept': 'application/json, text/event-stream',
                   'content-type': 'application/json'}
        raw = ('{"jsonrpc":"2.0","id":1,"method":"tools/call","method":"tools/list","params":'
               '{"name":"change","arguments":{}}}')
        listed = await self.http.post('/mcp', headers=headers, content=raw)
        self.assertIn('tools', listed.json()['result'])
        batch = await self.http.post('/mcp', headers=headers, content='[' + raw + ']')
        self.assertEqual(batch.status_code, 400)
        self.assertEqual(self.calls, [1])

    @running
    async def test_annotations_are_published(self):
        tools = {t['name']: t['annotations'] for t in (await self.rpc('tools/list')).json()['result']['tools']}
        self.assertTrue(tools['look']['readOnlyHint'])
        self.assertTrue(tools['change']['destructiveHint'])
        self.assertFalse(tools['change']['readOnlyHint'])

    @running
    async def test_advice_is_shown_and_internal_errors_are_not(self):
        shown = await self.call('explain')
        self.assertTrue(shown['isError'])
        self.assertIn('Search again', shown['content'][0]['text'])
        hidden = await self.call('crash')
        self.assertTrue(hidden['isError'])
        self.assertNotIn('internal detail', hidden['content'][0]['text'])

    @running
    async def test_large_file_payload_is_accepted(self):
        response = await self.rpc('tools/call', {'name': 'look', 'arguments': {'x': 'a' * (9 * 1024 * 1024)}})
        self.assertEqual(response.status_code, 200)

    @running
    async def test_readiness_and_metrics(self):
        self.assertEqual((await self.http.get('/readyz')).status_code, 200)
        self.ready = False
        self.assertEqual((await self.http.get('/readyz')).status_code, 503)
        await self.call('look')
        runtime.METRICS.dependency('nas', False)
        text = (await self.http.get('/metrics')).text
        self.assertIn('mcp_tool_calls_total{tool="look",status="ok"}', text)
        self.assertIn('mcp_dependency_up{dependency="nas"} 0', text)


if __name__ == '__main__':
    unittest.main()
