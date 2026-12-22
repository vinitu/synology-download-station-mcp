"""Fetch one small file from the public internet. Every connection, redirects included, is checked."""
import http.client
import ipaddress
import socket
import urllib.error
import urllib.parse
import urllib.request


def public_connection(address, timeout=None, source_address=None):
    """Resolve once, require public addresses only, and connect to exactly what was checked."""
    host, port = address
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not found or not all(ipaddress.ip_address(info[4][0]).is_global for info in found):
        raise ValueError('Only public internet addresses are allowed')
    error = None
    for family, kind, protocol, _name, target in found:
        sock = socket.socket(family, kind, protocol)
        try:
            sock.settimeout(timeout)
            sock.connect(target)
            return sock
        except OSError as exc:
            sock.close()
            error = exc
    raise error


class _HTTP(http.client.HTTPConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = public_connection


class _HTTPS(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = public_connection


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, request):
        return self.do_open(_HTTP, request)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, request):
        return self.do_open(_HTTPS, request, context=self._context)


def fetch_public(url, limit, timeout=30):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('The URL must be HTTP or HTTPS')
    opener = urllib.request.OpenerDirector()
    for handler in (_HTTPHandler(), _HTTPSHandler(), urllib.request.HTTPRedirectHandler(),
                    urllib.request.HTTPErrorProcessor(), urllib.request.HTTPDefaultErrorHandler()):
        opener.add_handler(handler)
    request = urllib.request.Request(url, headers={'User-Agent': 'synology-download-station-mcp/1.0'})
    try:
        with opener.open(request, timeout=timeout) as response:
            data = response.read(limit + 1)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'The site answered with HTTP {exc.code}') from None
    except (OSError, http.client.HTTPException) as exc:
        reason = getattr(exc, 'reason', None) or exc
        raise RuntimeError(f'The file could not be fetched: {type(reason).__name__}') from None
    if not data or len(data) > limit:
        raise ValueError('The file is empty or too large')
    return data
