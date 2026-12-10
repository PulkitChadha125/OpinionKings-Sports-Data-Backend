from datetime import date

from fastapi import APIRouter, Depends

from app.api.deps import get_ctx
from app.services import jobs
from app.state import AppState
from app.api import tags

router = APIRouter(prefix="/admin", tags=[tags.BACKEND_ADMIN])


@router.post("/sync-fixtures", summary="Fetch fixtures from OddsPapi into our database now",
             description="Runs the fixture sync job once (normally every FIXTURE_SYNC_INTERVAL_SEC when background "
                         "jobs are on): upcoming and live matches for SPORT_IDS on EXCHANGES, saved to the database.")
async def sync_fixtures(ctx: AppState = Depends(get_ctx)):
    return await jobs.sync_fixtures(ctx.session_factory, ctx.oddspapi, ctx.settings, ctx.hub)


@router.post("/activate-markets", summary="Activate markets starting within 24 h now",
             description="Runs the lifecycle job once: fixtures starting within ACTIVATION_WINDOW_HOURS move to ACTIVE "
                         "and get their exchange markets mapped. Slow (about 1 s per fixture).")
async def activate_markets(ctx: AppState = Depends(get_ctx)):
    return await jobs.activate_markets(ctx.session_factory, ctx.oddspapi, ctx.settings, ctx.hub)


@router.post("/link-sportsdataio", summary="Link our fixtures to SportsDataIO games",
             description="Matches fixtures to SportsDataIO games for `day` (default today). Needs SPORTSDATAIO_API_KEY "
                         "(503 until it is set).")
async def link_sportsdataio(day: date | None = None, ctx: AppState = Depends(get_ctx)):
    return await jobs.link_sportsdataio_soccer(ctx.session_factory, ctx.sportsdataio, ctx.settings, day)
