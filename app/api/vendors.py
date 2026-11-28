"""Read-only vendor passthrough for exploring the APIs during the trial.

GET /vendors/oddspapi/fixtures?sportId=10      -> https://v5.oddspapi.io/en/fixtures?sportId=10
GET /vendors/sportsdataio/v4/soccer/scores/json/Competitions
Keys are added server-side and never exposed. Disable in production.
"""

from fastapi import APIRouter, Depends, Request

from app.api import tags
from app.api.deps import get_ctx, provider_http_error
from app.providers.base import ProviderError
from app.state import AppState

router = APIRouter(prefix="/vendors")


def _kind(path: str) -> str:
    """Latency key for passthrough calls. Only the first path segment, so arbitrary paths
    can't create an unbounded number of tracker keys."""
    return "passthrough:" + (path.strip("/").split("/", 1)[0][:40] or "root")


@router.get("/oddspapi/{path:path}", tags=[tags.ODDSPAPI_RAW], summary="Raw OddsPapi GET (key added server-side)")
async def oddspapi(path: str, request: Request, ctx: AppState = Depends(get_ctx)):
    try:
        return await ctx.oddspapi.get(path, dict(request.query_params), kind=_kind(path))
    except ProviderError as exc:
        raise provider_http_error(exc)


@router.get("/sportsdataio/{path:path}", tags=[tags.SDIO_RAW], summary="Raw SportsDataIO GET (key added server-side)")
async def sportsdataio(path: str, request: Request, ctx: AppState = Depends(get_ctx)):
    try:
        return await ctx.sportsdataio.get(path, dict(request.query_params), kind=_kind(path))
    except ProviderError as exc:
        raise provider_http_error(exc)
