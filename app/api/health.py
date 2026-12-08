import asyncio

from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.api.deps import get_ctx
from app.services import contracts as contracts_svc
from app.services.master_contract import _market_cache
from app.models import LatencySummary
from app.state import AppState
from app.api import tags

router = APIRouter(tags=[tags.BACKEND_HEALTH])


@router.get("/health", summary="Service status, vendor keys and leak-watch counters",
            description="`providers`: whether each vendor key is set and the background OddsPapi stream state. "
                        "`runtime`: open asyncio tasks, WebSocket clients and upstream connections, and the size of each "
                        "in-memory cache. They return to their idle values when clients leave; a number that only grows "
                        "would be a leak.")
async def health(ctx: AppState = Depends(get_ctx)):
    return {
        "status": "ok",
        "providers": {
            "oddspapi": {"configured": ctx.oddspapi.configured,
                         "websocket": ctx.stream.status() if ctx.stream else None},
            "sportsdataio": {"configured": ctx.sportsdataio.configured},
        },
        "live_subscribers": ctx.hub.subscriber_count,
        # leak watch: these should fall back to their idle values when clients leave
        "runtime": {
            "asyncio_tasks": len(asyncio.all_tasks()),
            "ws_stream_clients": sum(f["clients"] for f in ctx.ticker_streams.status()["exchanges"].values()),
            "ws_stream_upstreams": len(ctx.ticker_streams.status()["exchanges"]),
            "ws_contract_upstreams": len(ctx.contract_streams.status()["upstreams"]),
            # bounded caches (they fill up to their cap, then stay flat)
            "live_hub_snapshots": len(ctx.hub.latest),
            "latency_keys": len(ctx.tracker._window),
            "odds_cache": len(contracts_svc._odds_cache),
            "fixture_id_cache": len(contracts_svc._fixture_ids),
            "market_catalogue_sports": len(_market_cache),
        },
    }


@router.get("/metrics/latency")
async def latency(ctx: AppState = Depends(get_ctx)):
    """Live latency/staleness per provider and endpoint (rolling window)."""
    return ctx.tracker.stats()


@router.get("/metrics/latency/history")
async def latency_history(provider: str | None = None, limit: int = 500, ctx: AppState = Depends(get_ctx)):
    """Persisted per-minute aggregates - the raw material for the vendor comparison report."""
    q = select(LatencySummary).order_by(LatencySummary.at.desc()).limit(limit)
    if provider:
        q = q.where(LatencySummary.provider == provider)
    async with ctx.session_factory() as session:
        rows = (await session.execute(q)).scalars().all()
    return [{"provider": r.provider, "kind": r.kind, "count": r.count, "errors": r.errors,
             "p50_ms": r.p50_ms, "p95_ms": r.p95_ms, "max_ms": r.max_ms, "at": r.at} for r in rows]
