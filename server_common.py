"""MCP HTTP app with optional bearer authentication and a liveness endpoint."""
import hmac
import os
import uvicorn
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route


class Authentication(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.url.path == '/healthz':
            return JSONResponse({'status': 'ok'})
        token = os.environ.get('MCP_BEARER_TOKEN')
        if token:
            supplied = request.headers.get('authorization', '')
            if not hmac.compare_digest(supplied, 'Bearer ' + token):
                return JSONResponse({'error': 'Unauthorized'}, status_code=401)
        return await call_next(request)


def run(server):
    app = server.streamable_http_app()
    app.add_middleware(Authentication)
    uvicorn.run(app, host='0.0.0.0', port=int(os.getenv('PORT', '8000')), log_level='info')
