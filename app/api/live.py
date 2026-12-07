import asyncio
import logging

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from app.api import tags
from app.api.deps import get_ctx, get_ws_ctx
from app.api.exchanges import Exchange
from app.providers.base import ProviderError
from app.services import contracts as svc
from app.services.contract_stream import UpstreamBusy
from app.state import AppState

log = logging.getLogger(__name__)
router = APIRouter(tags=[tags.BACKEND_LIVE])

HEARTBEAT_SEC = 25
HISTORY_CHUNK = 1000


@router.websocket("/ws/live")
async def live(websocket: WebSocket, fixture_id: str | None = None, ctx: AppState = Depends(get_ws_ctx)):
    """Frontend stream. `?fixture_id=<oddspapi id>` for one match, omit for everything.

    Messages: {"type": "scores"|"fixtures"|"odds"|"lifecycle", "fixtureId", "payload", ...}
    """
    await websocket.accept()
    topic = f"fixture:{fixture_id}" if fixture_id else "all"
    queue = ctx.hub.subscribe(topic)
    try:
        if fixture_id and topic in ctx.hub.latest:
            await websocket.send_json({"snapshot": True, **ctx.hub.latest[topic]})
        while True:
            try:
                msg = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SEC)
                await websocket.send_json(msg)
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "heartbeat"})
    except WebSocketDisconnect:
        pass
    finally:
        ctx.hub.unsubscribe(topic, queue)


async def _wait_disconnect(websocket: WebSocket) -> None:
    """Returns when the client goes away (we never expect messages from it)."""
    while True:
        msg = await websocket.receive()
        if msg["type"] == "websocket.disconnect":
            return


@router.websocket("/ws/contract")
async def contract(websocket: WebSocket, fixture: str | None = None, exchange: str = "kalshi",
                   ticker: str | None = None, odds_ids: str | None = None, history: bool = False,
                   history_limit: int | None = None, ctx: AppState = Depends(get_ws_ctx)):
    """Live feed for one match, or some of its contracts, on one exchange. Background jobs not needed.

    Query: `fixture` (OddsPapi fixture id or exchange event ticker; optional if `ticker`/`odds_ids` given),
    `exchange` (default kalshi), `ticker` / `odds_ids` (comma lists, only these contracts),
    `history=true` (send every past price change first), `history_limit` (last N per contract).

    Messages, in order: subscribed, snapshot, [history..., history_complete], then live
    odds / scores / clocks / fixtures / bookmakers, and heartbeat every 25 s. Errors: {"type": "error"}.
    """
    await websocket.accept()

    async def fail(message: str, code: int = 1008) -> None:
        await websocket.send_json({"type": "error", "message": message})
        await websocket.close(code=code)

    if exchange not in {e.value for e in Exchange}:
        return await fail(f"Unknown exchange {exchange!r}. Valid: {sorted(e.value for e in Exchange)}")
    tickers, ids = svc.csv_list(ticker), svc.csv_list(odds_ids)
    try:
        fixture_id = await svc.resolve_target(ctx.oddspapi, exchange, fixture, ids, tickers)
        svc.validate_odds_ids(ids, fixture_id, exchange)
    except (svc.ContractNotFound, ValueError, ProviderError) as exc:
        return await fail(str(exc))

    # Upstream first, then the REST snapshot: updates that happen while the snapshot is in flight are
    # already queued (OddsPapi's recommended order; every update is full latest state per contract).
    try:
        queue, up = await ctx.contract_streams.subscribe(fixture_id, exchange)
    except UpstreamBusy as exc:
        return await fail(str(exc), code=1013)

    disconnect = asyncio.create_task(_wait_disconnect(websocket))
    try:
        await websocket.send_json({"type": "subscribed", "fixtureId": fixture_id, "exchange": exchange,
                                   "tickers": tickers, "odds_ids": ids, "history": history,
                                   "upstream": up.stream.status()})
        try:
            snap = await svc.snapshot(ctx.oddspapi, fixture_id, exchange, ids, tickers)
        except (svc.ContractNotFound, ProviderError) as exc:
            return await fail(f"snapshot failed: {exc}", code=1011)
        await websocket.send_json({"type": "snapshot", **snap})
        selected = ({c["odds_id"] for c in snap["contracts"]} | set(ids)) if (ids or tickers) else None
        catalogue = await svc.catalogue_for(ctx.oddspapi, snap["fixture"]["sport_id"])

        if history:
            if not selected:
                await websocket.send_json({"type": "error", "message": "history=true needs `ticker` or `odds_ids` "
                                                                      "(history of a whole match is too large); "
                                                                      "continuing with live updates only"})
            else:
                try:
                    hist = await svc.history(ctx.oddspapi, fixture_id, exchange, sorted(selected), None,
                                             limit=history_limit, snap=snap)
                    total = 0
                    for c in hist["contracts"]:
                        rows = c.pop("history")
                        total += len(rows)
                        parts = max(1, -(-len(rows) // HISTORY_CHUNK))
                        for i in range(parts):
                            await websocket.send_json({
                                "type": "history", "odds_id": c["odds_id"], "ticker": c.get("ticker"),
                                "market_name": c.get("market_name"), "outcome_name": c.get("outcome_name"),
                                "opening": c.get("opening"), "closing": c.get("closing"),
                                "history_total": c["history_total"], "part": i + 1, "parts": parts,
                                "rows": rows[i * HISTORY_CHUNK:(i + 1) * HISTORY_CHUNK]})
                    await websocket.send_json({"type": "history_complete", "contracts": len(hist["contracts"]),
                                               "rows": total})
                except (svc.ContractNotFound, ValueError, ProviderError) as exc:
                    await websocket.send_json({"type": "error", "message": f"history failed: {exc}"})

        while not disconnect.done():
            getter = asyncio.create_task(queue.get())
            done, _ = await asyncio.wait({getter, disconnect}, timeout=HEARTBEAT_SEC,
                                         return_when=asyncio.FIRST_COMPLETED)
            if getter not in done:
                getter.cancel()
                if disconnect in done:
                    break
                await websocket.send_json({"type": "heartbeat", "upstream": up.stream.status()})
                continue
            out = svc.live_message(getter.result(), exchange, selected, tickers or None, catalogue)
            if out:
                await websocket.send_json(out)
    except (WebSocketDisconnect, RuntimeError):
        pass  # client closed while we were sending
    finally:
        disconnect.cancel()
        await ctx.contract_streams.unsubscribe(up, queue)


@router.get("/ws/contract/status", summary="Open /ws/contract upstream connections")
async def contract_status(ctx: AppState = Depends(get_ctx)):
    """One entry per match being streamed: subscribers, OddsPapi connection state, message counts, last error."""
    return ctx.contract_streams.status()
