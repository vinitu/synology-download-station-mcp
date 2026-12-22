"""Small DSM API client. Never logs credentials or session identifiers.

Identical in synology-file-station-mcp and synology-download-station-mcp.
"""
import hashlib
import hmac
import http.client
import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
import uuid

from mcp_runtime import METRICS


class DSMError(RuntimeError):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


# Codes shared by every DSM API, then the ones of each API family.
MEANINGS = {
    '': {100: 'unknown error', 101: 'invalid parameter', 102: 'the API does not exist', 103: 'the method does not exist',
         104: 'this API version is not supported', 105: 'the account has no permission', 106: 'the session timed out',
         107: 'the session was interrupted by another login', 119: 'the session is not valid'},
    'SYNO.API.Auth': {400: 'wrong account or password', 401: 'the account is disabled', 402: 'permission denied',
                      403: 'a two-factor code is required', 407: 'this address is blocked by DSM'},
    'SYNO.FileStation': {400: 'invalid parameter of a file operation', 401: 'unknown error of a file operation', 402: 'the system is too busy',
                         407: 'the operation is not permitted', 408: 'no such file or folder', 409: 'unsupported file system',
                         411: 'read-only file system', 412: 'the file name is too long', 414: 'the file already exists',
                         415: 'the disk quota is exceeded', 416: 'no space left on the volume', 418: 'illegal name or path',
                         419: 'illegal file name', 599: 'no such background task', 1100: 'the folder could not be created',
                         1200: 'the item could not be renamed', 1805: 'the file exists and overwrite was not requested'},
    'SYNO.DownloadStation': {400: 'the file upload failed', 401: 'the maximum number of tasks is reached', 402: 'the destination is denied',
                             403: 'the destination does not exist', 404: 'no such task', 405: 'invalid task action',
                             406: 'no default destination', 407: 'setting the destination failed', 408: 'the file does not exist'},
}


def dsm_error(result, api=''):
    code = (result.get('error') or {}).get('code', 'unknown')
    family = next((name for name in MEANINGS if name and api.startswith(name)), '')
    meaning = MEANINGS[family].get(code) or MEANINGS[''].get(code)
    return DSMError(f'DSM error {code}' + (f': {meaning}' if meaning else ''), code)


class PinnedContext(ssl.SSLContext):
    """Accept exactly one certificate. The NAS certificate is self-signed and has no IP address in it."""

    def __new__(cls, fingerprint):
        self = super().__new__(cls, ssl.PROTOCOL_TLS_CLIENT)
        self.check_hostname = False
        self.verify_mode = ssl.CERT_NONE
        return self

    def __init__(self, fingerprint):
        self.fingerprint = fingerprint.replace(':', '').lower()
        if len(self.fingerprint) != 64:
            raise ValueError('SYNOLOGY_CERT_SHA256 must be a SHA-256 fingerprint')

    def wrap_socket(self, *args, **kwargs):
        wrapped = super().wrap_socket(*args, **kwargs)
        found = hashlib.sha256(wrapped.getpeercert(True) or b'').hexdigest()
        if not hmac.compare_digest(found, self.fingerprint):
            wrapped.close()
            raise ssl.SSLCertVerificationError('The NAS certificate does not match SYNOLOGY_CERT_SHA256')
        return wrapped


class Client:
    def __init__(self, session):
        self.base = os.environ['SYNOLOGY_BASE_URL'].rstrip('/')
        self.username = os.environ['SYNOLOGY_USERNAME']
        self.password = os.environ['SYNOLOGY_PASSWORD']
        self.session = session
        self.sid = None
        self.timeout = float(os.getenv('SYNOLOGY_TIMEOUT', '30'))
        ca = os.getenv('SYNOLOGY_CA_FILE') or None
        pin = os.getenv('SYNOLOGY_CERT_SHA256', '')
        self.context = PinnedContext(pin) if pin else ssl.create_default_context(cafile=ca)
        if not pin and os.getenv('SYNOLOGY_INSECURE_TLS', '').lower() in ('true', '1'):
            self.context = ssl._create_unverified_context()

    def _request(self, path, fields, file=None, binary=False):
        headers = {}
        if self.sid:
            headers['Cookie'] = 'id=' + self.sid
        if file is None:
            data = urllib.parse.urlencode(fields).encode()
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
        else:
            filename, content, fieldname = file
            if any(c in filename for c in '\r\n"'):
                raise ValueError('Invalid file name')
            boundary = '----synology-' + uuid.uuid4().hex
            parts = []
            for k, v in fields.items():
                parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()]
            parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="{fieldname}"; filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode(), content, f'\r\n--{boundary}--\r\n'.encode()]
            data = b''.join(parts)
            headers['Content-Type'] = 'multipart/form-data; boundary=' + boundary
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method='POST')
        try:
            with urllib.request.urlopen(request, context=self.context, timeout=self.timeout) as response:
                payload = response.read(8 * 1024 * 1024 + 1) if binary else response.read()
            METRICS.dependency('dsm', True)
        except urllib.error.HTTPError as exc:
            METRICS.dependency('dsm', exc.code < 500)
            raise DSMError(f'DSM HTTP error {exc.code}') from None
        except (OSError, http.client.HTTPException) as exc:
            METRICS.dependency('dsm', False)
            reason = getattr(exc, 'reason', None) or exc
            raise DSMError(f'DSM connection failed: {type(reason).__name__}') from None
        if binary:
            # File Station download mode=open reports errors with HTTP status 404;
            # a successful body is the file itself, including arbitrary JSON.
            return payload
        try:
            result = json.loads(payload)
        except ValueError:
            raise DSMError('DSM returned invalid JSON') from None
        if not result.get('success'):
            raise dsm_error(result, str(fields.get('api', '')))
        return result.get('data', {})

    def login(self):
        data = self._request('/webapi/auth.cgi', {'api':'SYNO.API.Auth','version':'3','method':'login','account':self.username,'passwd':self.password,'session':self.session,'format':'cookie'})
        self.sid = data['sid']

    def call(self, api, method, version=2, params=None, path='/webapi/entry.cgi', file=None, binary=False):
        if not self.sid:
            self.login()
        fields = {'api':api, 'version':str(version), 'method':method}
        fields.update(params or {})
        fields['_sid'] = self.sid
        return self._request(path, fields, file=file, binary=binary)

    def close(self):
        if self.sid:
            try:
                self._request('/webapi/auth.cgi', {'api':'SYNO.API.Auth','version':'3','method':'logout','session':self.session})
            except Exception:
                pass
            self.sid = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
