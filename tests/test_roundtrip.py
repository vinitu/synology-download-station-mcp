import importlib
import json
import os
import sys
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import server
from server_common import Authentication

class Response:
 def __init__(self,body): self.body=body
 def __enter__(self): return self
 def __exit__(self,*args): return None
 def read(self,*args): return self.body

class TestRoundTrip(unittest.IsolatedAsyncioTestCase):
 async def test_mcp_to_dsm_crud(self):
  seen=[]
  def fake_open(req,**kwargs):
   body=req.data or b''
   if 'multipart/form-data' in req.headers.get('Content-type',''):
    seen.append(('SYNO.DownloadStation2.Task','create'))
    self.assertIn(b'dtorrent',body)
    return Response(b'{"success":true,"data":{}}')
   args={k:v[0] for k,v in urllib.parse.parse_qs(body.decode()).items()}
   api=args['api']; method=args['method']; seen.append((api,method))
   if api=='SYNO.API.Auth': result={'sid':'fake-session'} if method=='login' else {}
   elif api=='SYNO.DownloadStation2.Settings.Location': result={'default_destination':'downloads'}
   elif method in ('pause','resume','edit','delete'): result=[{'id':'dbid_1','error':0}]
   else: result={'tasks':[{'id':'dbid_1'}]}
   return Response(json.dumps({'success':True,'data':result}).encode())
  app=importlib.reload(server).mcp.streamable_http_app(); app.add_middleware(Authentication)
  env={'MCP_BEARER_TOKEN':'test','SYNOLOGY_BASE_URL':'https://example.invalid','SYNOLOGY_USERNAME':'test','SYNOLOGY_PASSWORD':'secret'}
  async with app.router.lifespan_context(app):
   with patch.dict(os.environ,env),patch('urllib.request.urlopen',side_effect=fake_open):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver') as http:
     hdr={'authorization':'Bearer test','accept':'application/json, text/event-stream'}
     calls=[('list_downloads',{}),('get_download',{'task_id':'dbid_1'}),('create_download',{'uri':'https://example.com/a.zip','destination_path':'downloads/other'}),('create_torrent',{'filename':'file.torrent','content_base64':'ZHRvcnJlbnQ=','destination_path':'downloads/Movies/sort'}),('edit_download',{'task_id':'dbid_1','destination_path':'downloads/other'}),('pause_download',{'task_id':'dbid_1'}),('resume_download',{'task_id':'dbid_1'}),('delete_download',{'task_id':'dbid_1'})]
     for i,(name,args) in enumerate(calls):
      response=await http.post('/mcp',headers=hdr,json={'jsonrpc':'2.0','id':i+1,'method':'tools/call','params':{'name':name,'arguments':args}})
      self.assertEqual(response.status_code,200,response.text)
      self.assertFalse(response.json()['result'].get('isError',False),response.text)
  for op in [('SYNO.DownloadStation.Task','list'),('SYNO.DownloadStation.Task','getinfo'),('SYNO.DownloadStation.Task','create'),('SYNO.DownloadStation2.Task','create'),('SYNO.DownloadStation.Task','edit'),('SYNO.DownloadStation.Task','pause'),('SYNO.DownloadStation.Task','resume'),('SYNO.DownloadStation.Task','delete')]: self.assertIn(op,seen)

if __name__=='__main__': unittest.main()
