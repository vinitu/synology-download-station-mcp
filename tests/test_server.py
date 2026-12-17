import base64
import asyncio
import json
import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock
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


class TorrentHandoffTests(unittest.TestCase):
    def test_fetch_uses_service_auth_and_requests_torrent_tool(self):
        calls = []
        @asynccontextmanager
        async def fake_transport(url, headers, timeout):
            calls.append((url, headers, timeout))
            yield ('reader', 'writer', None)
        class FakeSession:
            def __init__(self, read, write): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            async def initialize(self): pass
            async def call_tool(self, name, args, **kwargs):
                calls.append((name, args))
                return SimpleNamespace(isError=False, content=[SimpleNamespace(text=json.dumps({'provider': 'rutracker', 'type': 'torrent', 'content_base64': 'ZA=='}))])
        with patch.dict('os.environ', {'TORRENTS_MCP_TOKEN': 'test-token', 'TORRENTS_MCP_URL': 'http://test/mcp'}), patch.object(server, 'streamablehttp_client', fake_transport), patch.object(server, 'ClientSession', FakeSession):
            result = asyncio.run(server.fetch_torrent_release('rutracker', '123'))
        self.assertEqual(calls[0], ('http://test/mcp', {'Authorization': 'Bearer test-token'}, 180))
        self.assertEqual(calls[1], ('get_torrent_release', {'provider': 'rutracker', 'release_id': '123'}))
        self.assertEqual(result['provider'], 'rutracker')

    def test_exact_release_is_uploaded_without_returning_payload(self):
        encoded = base64.b64encode(b'd4:infode').decode()
        release = {'provider': 'rutracker', 'type': 'torrent', 'content_base64': encoded}
        with patch.object(server, 'fetch_torrent_release', AsyncMock(return_value=release)) as fetch, patch.object(server, 'create_torrent', return_value={'id': 'dbid_1'}) as upload:
            result = asyncio.run(server.create_torrent_from_release('rutracker', '123', 'downloads/Movies/sort'))
        fetch.assert_awaited_once_with('rutracker', '123')
        upload.assert_called_once_with('rutracker-123.torrent', encoded, 'downloads/Movies/sort')
        self.assertEqual(result, {'provider': 'rutracker', 'release_id': '123', 'result': {'id': 'dbid_1'}})

    def test_invalid_or_magnet_result_never_creates_a_task(self):
        for release in ({'provider': 'rutor', 'type': 'magnet'}, {'provider': 'other', 'type': 'torrent'}, {'provider': 'rutracker', 'type': 'torrent', 'content_base64': '!!!!'}):
            with self.subTest(release=release), patch.object(server, 'fetch_torrent_release', AsyncMock(return_value=release)), patch.object(server, 'create_torrent') as upload:
                with self.assertRaises(ValueError):
                    asyncio.run(server.create_torrent_from_release('rutracker', '123', 'downloads/Movies/sort'))
                upload.assert_not_called()

    def test_invalid_identifier_or_destination_does_not_fetch(self):
        with patch.object(server, 'fetch_torrent_release', AsyncMock()) as fetch:
            for provider, release_id, destination_path in [('rutracker', '../1', 'downloads/a'), ('rutracker', '1', '/downloads/a')]:
                with self.assertRaises(ValueError):
                    asyncio.run(server.create_torrent_from_release(provider, release_id, destination_path))
            fetch.assert_not_awaited()
