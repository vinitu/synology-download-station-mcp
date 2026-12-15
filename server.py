"""MCP tools for Synology Download Station."""
import base64
import json
import urllib.parse
import urllib.request
from mcp.server.fastmcp import FastMCP
from client import Client, DSMError
from server_common import run

mcp = FastMCP('synology-download-station', host='0.0.0.0', stateless_http=True, json_response=True)


def legacy(client, method, params):
    result = client.call('SYNO.DownloadStation.Task', method, 3, params, path='/webapi/DownloadStation/task.cgi')
    if isinstance(result, list):
        failed = [entry for entry in result if entry.get('error', 0) not in (0, None)]
        if failed:
            raise DSMError('Download Station task operation failed: ' + json.dumps(failed))
    return {'tasks':result} if isinstance(result, list) else result


def destination(client, path):
    if not path or path.startswith('/'):
        raise ValueError('destination must be a share-relative path')
    current = client.call('SYNO.DownloadStation2.Settings.Location', 'get', 1)
    if not current.get('default_destination'):
        client.call('SYNO.DownloadStation2.Settings.Location', 'set', 1, {'default_destination':path.split('/')[0]})


@mcp.tool()
def list_downloads(offset: int = 0, limit: int = 100) -> dict:
    """List Download Station tasks, status, progress and transfer statistics."""
    with Client('DownloadStation') as client:
        return legacy(client, 'list', {'offset':offset,'limit':limit,'additional':'detail,transfer'})


@mcp.tool()
def get_download(task_id: str) -> dict:
    """Get details and status for a download task."""
    with Client('DownloadStation') as client:
        return legacy(client, 'getinfo', {'id':task_id,'additional':'detail,transfer,file,tracker'})


@mcp.tool()
def create_download(uri: str, destination_path: str) -> dict:
    """Add an HTTP or FTP download with an explicit share-relative destination."""
    with Client('DownloadStation') as client:
        destination(client, destination_path)
        return legacy(client, 'create', {'uri':uri,'destination':destination_path})


@mcp.tool()
def create_torrent(filename: str, content_base64: str, destination_path: str) -> dict:
    """Upload base64 encoded .torrent content and start it in the chosen destination."""
    if not filename.lower().endswith('.torrent') or '/' in filename:
        raise ValueError('filename must be a .torrent file name')
    content = base64.b64decode(content_base64, validate=True)
    if len(content) > 8 * 1024 * 1024:
        raise ValueError('Torrent file exceeds 8 MiB')
    with Client('DownloadStation') as client:
        destination(client, destination_path)
        return client.call('SYNO.DownloadStation2.Task', 'create', 2, {'type':'"file"','file':'["torrent"]','destination':json.dumps(destination_path),'create_list':'false','size':str(len(content))}, path='/webapi/entry.cgi/SYNO.DownloadStation2.Task',file=(filename,content,'torrent'))


@mcp.tool()
def create_torrent_url(torrent_url: str, destination_path: str) -> dict:
    """Fetch a direct .torrent URL, then upload the torrent bytes to Download Station."""
    parsed = urllib.parse.urlsplit(torrent_url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('torrent_url must be an HTTP or HTTPS URL')
    request = urllib.request.Request(torrent_url, headers={'User-Agent':'synology-download-station-mcp/1.0'})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read(8 * 1024 * 1024 + 1)
    if not data or len(data) > 8 * 1024 * 1024 or not data.startswith(b'd'):
        raise ValueError('URL did not return a valid-size torrent file')
    return create_torrent('download.torrent', base64.b64encode(data).decode('ascii'), destination_path)


@mcp.tool()
def edit_download(task_id: str, destination_path: str) -> dict:
    """Change a download task's destination to an existing share-relative folder."""
    with Client('DownloadStation') as client:
        return legacy(client, 'edit', {'id':task_id,'destination':destination_path})


@mcp.tool()
def pause_download(task_id: str) -> dict:
    """Pause one download task."""
    with Client('DownloadStation') as client:
        return legacy(client, 'pause', {'id':task_id})


@mcp.tool()
def resume_download(task_id: str) -> dict:
    """Resume one download task."""
    with Client('DownloadStation') as client:
        return legacy(client, 'resume', {'id':task_id})


@mcp.tool()
def delete_download(task_id: str, force_complete: bool = False) -> dict:
    """Delete one Download Station task; force_complete moves incomplete data."""
    with Client('DownloadStation') as client:
        return legacy(client, 'delete', {'id':task_id,'force_complete':str(force_complete).lower()})


if __name__ == '__main__':
    run(mcp)
