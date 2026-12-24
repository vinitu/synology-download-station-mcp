"""MCP tools for Synology Download Station."""
import base64
import asyncio
import json
import os
import re
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from client import Client, DSMError
from mcp_runtime import Server, env_tokens, serve
from public_fetch import fetch_public

server = Server('synology-download-station')
tokens = env_tokens('MCP_BEARER_TOKEN', 'MCP_ADDITIONAL_BEARER_TOKEN')
MAX_TORRENT = 8 * 1024 * 1024


def legacy(client, method, params):
    result = client.call('SYNO.DownloadStation.Task', method, 3, params, path='/webapi/DownloadStation/task.cgi')
    if isinstance(result, list):
        failed = [entry for entry in result if entry.get('error', 0) not in (0, None)]
        if failed:
            raise DSMError('Download Station task operation failed: ' + json.dumps(failed))
    return {'tasks':result} if isinstance(result, list) else result


def valid_destination(path):
    if (not isinstance(path, str) or not path or path.startswith('/') or '\\' in path
            or any(part in ('', '.', '..') for part in path.split('/'))):
        raise ValueError('destination must be a share-relative path')


def destination(client, path):
    valid_destination(path)
    current = client.call('SYNO.DownloadStation2.Settings.Location', 'get', 1)
    if not current.get('default_destination'):
        raise DSMError('Download Station has no default destination; configure it in DSM before creating tasks')


@server.tool(read=True)
def list_downloads(offset: int = 0, limit: int = 100) -> dict:
    """List Download Station tasks, status, progress and transfer statistics."""
    with Client('DownloadStation') as client:
        return legacy(client, 'list', {'offset':offset,'limit':limit,'additional':'detail,transfer'})


@server.tool(read=True)
def get_download(task_id: str) -> dict:
    """Get details and status for a download task."""
    with Client('DownloadStation') as client:
        return legacy(client, 'getinfo', {'id':task_id,'additional':'detail,transfer,file,tracker'})


@server.tool()
def create_download(uri: str, destination_path: str) -> dict:
    """Add an HTTP or FTP download with an explicit share-relative destination."""
    valid_destination(destination_path)
    with Client('DownloadStation') as client:
        destination(client, destination_path)
        return legacy(client, 'create', {'uri':uri,'destination':destination_path})


@server.tool()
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


@server.tool()
def create_torrent_url(torrent_url: str, destination_path: str) -> dict:
    """Fetch a direct .torrent URL from a public site, then upload the torrent to Download Station. Private and cluster addresses are refused."""
    valid_destination(destination_path)
    data = fetch_public(torrent_url, MAX_TORRENT)
    if not data.startswith(b'd'):
        raise ValueError('URL did not return a valid-size torrent file')
    return create_torrent('download.torrent', base64.b64encode(data).decode('ascii'), destination_path)


async def fetch_torrent_release(provider: str, release_id: str) -> dict:
    """Fetch from the configured Torrents MCP without returning bytes to the model."""
    url = os.environ.get('TORRENTS_MCP_URL', 'http://torrents-mcp.ai.svc.cluster.local:8000/mcp')
    token = os.environ.get('TORRENTS_MCP_TOKEN', '')
    if not token:
        raise RuntimeError('Torrents MCP authentication is not configured')
    try:
        async with httpx2.AsyncClient(headers={'Authorization': 'Bearer ' + token}, timeout=180) as http:
            async with streamable_http_client(url, http_client=http) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool('get_torrent_release', {'provider': provider, 'release_id': release_id}, read_timeout_seconds=180)
        if result.is_error or len(result.content) != 1:
            raise RuntimeError('Torrents MCP could not retrieve the release')
        data = json.loads(result.content[0].text)
    except Exception as exc:
        raise RuntimeError('Torrents MCP could not retrieve the release') from exc
    if not isinstance(data, dict) or data.get('provider') != provider or data.get('type') != 'torrent':
        raise ValueError('Selected provider did not return a torrent file; no task was created')
    return data


@server.tool()
async def create_torrent_from_release(provider: str, release_id: str, destination_path: str) -> dict:
    """Retrieve a specific torrent from Torrents MCP and upload it to Download Station.

    Only call for a user-requested release after checking destination, capacity and duplicates.
    Does not switch providers or fall back to magnets. A timeout may leave an unknown outcome;
    inspect the queue before retrying.
    """
    if not re.fullmatch(r'[a-z][a-z0-9_]{0,40}', provider) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', release_id):
        raise ValueError('Invalid provider or release_id')
    valid_destination(destination_path)
    data = await fetch_torrent_release(provider, release_id)
    if not isinstance(data, dict) or data.get('provider') != provider or data.get('type') != 'torrent':
        raise ValueError('Selected provider did not return a torrent file; no task was created')
    try:
        content = base64.b64decode(data.get('content_base64', ''), validate=True)
    except Exception as exc:
        raise ValueError('Provider returned invalid torrent data') from exc
    if not content.startswith(b'd') or len(content) > 8 * 1024 * 1024:
        raise ValueError('Provider returned invalid torrent data')
    filename = f'{provider}-{release_id}.torrent'
    result = await asyncio.to_thread(create_torrent, filename, data['content_base64'], destination_path)
    return {'provider': provider, 'release_id': release_id, 'result': result}


@server.tool(idempotent=True)
def edit_download(task_id: str, destination_path: str) -> dict:
    """Change a download task's destination to an existing share-relative folder."""
    valid_destination(destination_path)
    with Client('DownloadStation') as client:
        return legacy(client, 'edit', {'id':task_id,'destination':destination_path})


@server.tool(idempotent=True)
def pause_download(task_id: str) -> dict:
    """Pause one download task."""
    with Client('DownloadStation') as client:
        return legacy(client, 'pause', {'id':task_id})


@server.tool(idempotent=True)
def resume_download(task_id: str) -> dict:
    """Resume one download task."""
    with Client('DownloadStation') as client:
        return legacy(client, 'resume', {'id':task_id})


@server.tool(destructive=True)
def delete_download(task_id: str, force_complete: bool = False) -> dict:
    """Delete one Download Station task; force_complete moves incomplete data."""
    with Client('DownloadStation') as client:
        return legacy(client, 'delete', {'id':task_id,'force_complete':str(force_complete).lower()})


if __name__ == '__main__':
    serve(server.app(tokens), tokens)
