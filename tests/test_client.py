import io
import json
import os
import sys
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from client import Client, DSMError

class Response:
 def __init__(self, value): self.body=io.BytesIO(json.dumps(value).encode())
 def __enter__(self): return self
 def __exit__(self, *args): pass
 def read(self, *args): return self.body.read(*args)

class ClientTests(unittest.TestCase):
 def setUp(self):
  self.environment=patch.dict(os.environ, {'SYNOLOGY_BASE_URL':'https://example.invalid:5001','SYNOLOGY_USERNAME':'person','SYNOLOGY_PASSWORD':'secret'}, clear=False)
  self.environment.start()
 def tearDown(self): self.environment.stop()
 def test_post_login_session_and_logout(self):
  responses=[Response({'success':True,'data':{'sid':'session-secret'}}),Response({'success':True,'data':{'shares':[]}}),Response({'success':True})]
  with patch('urllib.request.urlopen',side_effect=responses) as fake:
   with Client('FileStation') as c:
    self.assertEqual(c.call('SYNO.FileStation.List','list_share'),{'shares':[]})
  login=fake.call_args_list[0].args[0]
  operation=fake.call_args_list[1].args[0]
  self.assertEqual(login.get_method(),'POST')
  self.assertNotIn('secret',login.full_url)
  self.assertEqual(urllib.parse.parse_qs(operation.data.decode())['_sid'],['session-secret'])
  self.assertEqual(fake.call_count,3)
 def test_api_error_does_not_expose_payload(self):
  with patch('urllib.request.urlopen',return_value=Response({'success':False,'error':{'code':401},'secret':'should-not-leak'})):
   with self.assertRaises(DSMError) as err: Client('FileStation').login()
  self.assertEqual(str(err.exception),'DSM error 401')

if __name__ == '__main__': unittest.main()
