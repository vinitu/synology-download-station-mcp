"""Small DSM API client. Never logs credentials or session identifiers."""
import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
import uuid


class DSMError(RuntimeError):
    pass


class Client:
    def __init__(self, session):
        self.base = os.environ['SYNOLOGY_BASE_URL'].rstrip('/')
        self.username = os.environ['SYNOLOGY_USERNAME']
        self.password = os.environ['SYNOLOGY_PASSWORD']
        self.session = session
        self.sid = None
        self.timeout = float(os.getenv('SYNOLOGY_TIMEOUT', '30'))
        ca = os.getenv('SYNOLOGY_CA_FILE') or None
        self.context = ssl.create_default_context(cafile=ca)
        if os.getenv('SYNOLOGY_INSECURE_TLS', '').lower() in ('true', '1'):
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
        except urllib.error.HTTPError as exc:
            raise DSMError(f'DSM HTTP error {exc.code}') from None
        except urllib.error.URLError as exc:
            raise DSMError(f'DSM connection failed: {type(exc.reason).__name__}') from None
        if binary:
            try:
                error = json.loads(payload)
            except (ValueError, UnicodeDecodeError):
                return payload
            if isinstance(error, dict) and error.get('success') is False:
                raise DSMError(f'DSM error {(error.get("error") or {}).get("code", "unknown")}')
            return payload
        try:
            result = json.loads(payload)
        except ValueError:
            raise DSMError('DSM returned invalid JSON') from None
        if not result.get('success'):
            raise DSMError(f'DSM error {(result.get("error") or {}).get("code", "unknown")}')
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
