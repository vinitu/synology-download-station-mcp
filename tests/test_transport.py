import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx2
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import server

class TransportTest(unittest.IsolatedAsyncioTestCase):
    async def test_health_auth_and_mcp_initialize(self):
        app=server.server.app(server.tokens)
        with patch.dict(os.environ, {'MCP_BEARER_TOKEN':'test-secret'}):
            async with app.router.lifespan_context(app):
                async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app),base_url='http://testserver') as client:
                    self.assertEqual((await client.get('/healthz')).status_code,200)
                    self.assertEqual((await client.post('/mcp')).status_code,401)
                    response=await client.post('/mcp',headers={'authorization':'Bearer test-secret','accept':'application/json, text/event-stream'},json={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'test','version':'1'}}})
                    self.assertEqual(response.status_code,200, response.text)
                    self.assertEqual(response.json()['result']['serverInfo']['name'],'synology-download-station')

    async def test_each_caller_has_its_own_token(self):
        app=server.server.app(server.tokens)
        with patch.dict(os.environ, {'MCP_BEARER_TOKEN':'first-caller','MCP_ADDITIONAL_BEARER_TOKEN':'second-caller'}):
            async with app.router.lifespan_context(app):
                async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app),base_url='http://testserver') as client:
                    for token, status in (('first-caller',200),('second-caller',200),('other',401),('',401)):
                        response=await client.post('/mcp',headers={'authorization':'Bearer '+token,'accept':'application/json, text/event-stream'},json={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'test','version':'1'}}})
                        self.assertEqual(response.status_code,status)

if __name__ == '__main__': unittest.main()
