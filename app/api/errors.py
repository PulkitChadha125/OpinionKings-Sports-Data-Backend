"""Vendor errors are passed to our clients unchanged.

When OddsPapi (or SportsDataIO) answers with an error, e.g. an expired key:
    401 {"error":401,"message":"invalid apiKey","code":"invalid_api_key"}
our API answers with the same status and the same JSON body, plus the header `X-Error-Source: <provider>`
so the frontend can tell a vendor error from one of ours. Cases without a usable vendor body use the same
shape: no response at all -> 504 `upstream_unreachable`; non-JSON body (e.g. an HTML error page) -> the
vendor's status with the text in `message`. A missing key in our .env stays our own 503 `{"detail": ...}`.
"""

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

from app.providers.base import MissingCredentials, ProviderError

SOURCE_HEADER = "X-Error-Source"


def upstream_error(exc: ProviderError) -> tuple[int, Any]:
    """(HTTP status, JSON body) to send to our client for a vendor error."""
    if exc.status is None:
        return 504, {"error": 504, "message": f"{exc.provider} did not respond: {exc.message}",
                     "code": "upstream_unreachable"}
    if exc.body is not None:
        return exc.status, exc.body
    return exc.status, {"error": exc.status, "message": exc.message, "code": "upstream_error"}


def ws_error_fields(exc: Exception) -> dict:
    """Extra fields for a WebSocket `{"type": "error"}` message caused by a vendor error (empty otherwise)."""
    if not isinstance(exc, ProviderError) or isinstance(exc, MissingCredentials):
        return {}
    status, body = upstream_error(exc)
    return {"source": exc.provider, "status": status, "upstream": body}


async def provider_error_handler(request: Request, exc: ProviderError) -> JSONResponse:
    if isinstance(exc, MissingCredentials):
        return JSONResponse(status_code=503, content={"detail": exc.message})
    status, body = upstream_error(exc)
    return JSONResponse(status_code=status, content=body, headers={SOURCE_HEADER: exc.provider})
