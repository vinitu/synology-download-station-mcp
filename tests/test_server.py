import base64
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import server

class FakeClient:
    last = None
    def __init__(self, session): self.calls=[]; FakeClient.last=self
    def __enter__(self): return self
    def __exit__(self,*args): return None
    def call(self,api,method,version,params=None,**kwargs):
        self.calls.append((api,method,version,params,kwargs))
        return {'default_destination':'downloads'} if api.endswith('Settings.Location') else {}

class DownloadStationTests(unittest.TestCase):
    def test_local_torrent_uses_dsm7_multipart(self):
        with patch.object(server,'Client',FakeClient):
            server.create_torrent('example.torrent',base64.b64encode(b'data').decode(),'downloads/Movies/sort')
            api,method,version,params,kwargs=FakeClient.last.calls[-1]
            self.assertEqual((api,method,version),('SYNO.DownloadStation2.Task','create',2))
            self.assertEqual(kwargs['file'],('example.torrent',b'data','torrent'))
            self.assertEqual(kwargs['path'],'/webapi/entry.cgi/SYNO.DownloadStation2.Task')

    def test_missing_default_destination_does_not_change_settings_or_create_task(self):
        class NoDefault(FakeClient):
            def call(self,api,method,version,params=None,**kwargs):
                self.calls.append((api,method,version,params,kwargs))
                return {}
        with patch.object(server,'Client',NoDefault):
            with self.assertRaisesRegex(server.DSMError, 'no default destination'):
                server.create_download('https://example.com/archive.zip','downloads/files')
            self.assertEqual([(call[0],call[1]) for call in FakeClient.last.calls],
                             [('SYNO.DownloadStation2.Settings.Location','get')])

    def test_edit_destination(self):
        with patch.object(server,'Client',FakeClient):
            server.edit_download('dbid_1','downloads/Movies/sort')
            self.assertEqual(FakeClient.last.calls[-1][1],'edit')

    def test_delete_single_task_and_preserves_partial_files(self):
        with patch.object(server,'Client',FakeClient):
            server.delete_download('dbid_1')
            self.assertEqual(FakeClient.last.calls[-1][3],{'id':'dbid_1','force_complete':'false'})

    def test_fails_when_task_operation_reports_error(self):
        c=FakeClient('DownloadStation')
        with patch.object(c,'call',return_value=[{'id':'dbid_1','error':405}]):
            with self.assertRaises(server.DSMError): server.legacy(c,'delete',{'id':'dbid_1'})

if __name__ == '__main__': unittest.main()

class DownloadReturnTypesTests(unittest.TestCase):
    def test_task_actions_return_object_when_dsm_returns_list(self):
        c=FakeClient('DownloadStation')
        with patch.object(c,'call',return_value=[{'id':'dbid_1','error':0}]):
            self.assertEqual(server.legacy(c,'pause',{'id':'dbid_1'}),{'tasks':[{'id':'dbid_1','error':0}]})
