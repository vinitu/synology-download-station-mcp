import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from server import mcp
from server_common import Authentication

class TransportTest(unittest.IsolatedAsyncioTestCase):
    async def test_health_auth_and_mcp_initialize(self):
        app=mcp.streamable_http_app()
        app.add_middleware(Authentication)
        with patch.dict(os.environ, {'MCP_BEARER_TOKEN':'test-secret'}):
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver') as client:
                    self.assertEqual((await client.get('/healthz')).status_code,200)
                    self.assertEqual((await client.post('/mcp')).status_code,401)
                    response=await client.post('/mcp',headers={'authorization':'Bearer test-secret','accept':'application/json, text/event-stream'},json={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'test','version':'1'}}})
                    self.assertEqual(response.status_code,200, response.text)
                    self.assertEqual(response.json()['result']['serverInfo']['name'],'synology-download-station')

if __name__ == '__main__': unittest.main()
