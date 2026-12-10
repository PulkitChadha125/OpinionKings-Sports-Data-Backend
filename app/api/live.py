import asyncio
import json
import logging

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from app.api import tags
from app.api.deps import get_ctx, get_ws_ctx
from app.api.exchanges import Exchange
from app.api.errors import ws_error_fields
from app.providers.base import ProviderError
from app.services import contracts as svc
from app.services.contract_stream import UpstreamBusy
from app.services.master_contract import _market_cache
from app.services.ticker_stream import FixtureSub, Session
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


async def _send_history(send, ctx: AppState, fixture_id: str, exchange: str, odds_ids: list[str],
                        limit: int | None, snap: dict) -> None:
    """Every past price change of the given contracts, as `history` chunks then `history_complete`."""
    try:
        hist = await svc.history(ctx.oddspapi, fixture_id, exchange, odds_ids, None, limit=limit, snap=snap)
    except (svc.ContractNotFound, ValueError, ProviderError) as exc:
        await send({"type": "error", "fixtureId": fixture_id, "message": f"history failed: {exc}", **ws_error_fields(exc)})
        return
    total = 0
    for c in hist["contracts"]:
        rows = c.pop("history")
        total += len(rows)
        parts = max(1, -(-len(rows) // HISTORY_CHUNK))
        for i in range(parts):
            await send({
                "type": "history", "fixtureId": fixture_id, "odds_id": c["odds_id"], "ticker": c.get("ticker"),
                "market_name": c.get("market_name"), "outcome_name": c.get("outcome_name"),
                "opening": c.get("opening"), "closing": c.get("closing"),
                "history_total": c["history_total"], "part": i + 1, "parts": parts,
                "rows": rows[i * HISTORY_CHUNK:(i + 1) * HISTORY_CHUNK]})
    await send({"type": "history_complete", "fixtureId": fixture_id, "contracts": len(hist["contracts"]),
                "rows": total})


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

    async def fail(message: str, code: int = 1008, exc: Exception | None = None) -> None:
        await websocket.send_json({"type": "error", "message": message, **ws_error_fields(exc)})
        await websocket.close(code=code)

    if exchange not in {e.value for e in Exchange}:
        return await fail(f"Unknown exchange {exchange!r}. Valid: {sorted(e.value for e in Exchange)}")
    tickers, ids = svc.csv_list(ticker), svc.csv_list(odds_ids)
    try:
        fixture_id = await svc.resolve_target(ctx.oddspapi, exchange, fixture, ids, tickers)
        svc.validate_odds_ids(ids, fixture_id, exchange)
    except (svc.ContractNotFound, ValueError, ProviderError) as exc:
        return await fail(str(exc), exc=exc)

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
            return await fail(f"snapshot failed: {exc}", code=1011, exc=exc)
        await websocket.send_json({"type": "snapshot", **snap})
        selected = ({c["odds_id"] for c in snap["contracts"]} | set(ids)) if (ids or tickers) else None
        catalogue = await svc.catalogue_for(ctx.oddspapi, snap["fixture"]["sport_id"])

        if history:
            if not selected:
                await websocket.send_json({"type": "error", "message": "history=true needs `ticker` or `odds_ids` "
                                                                      "(history of a whole match is too large); "
                                                                      "continuing with live updates only"})
            else:
                await _send_history(websocket.send_json, ctx, fixture_id, exchange, sorted(selected), history_limit, snap)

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


# --- /ws/stream: subscribe to exchange tickers by message ----------------------------------------------

MAX_STREAM_TICKERS = 500


_all_catalogue: dict = {"sports": -1, "outcomes": {}}


def _catalogue_all_sports() -> dict:
    """Market names for every sport loaded so far (all-data mode has no sport per client)."""
    if _all_catalogue["sports"] != len(_market_cache):
        merged: dict = {}
        for cat in list(_market_cache.values()):
            merged.update(cat)
        _all_catalogue.update(sports=len(_market_cache), outcomes=merged)
    return _all_catalogue["outcomes"]


def _stream_message(msg: dict, sub: FixtureSub | None, exchange: str) -> dict | None:
    """Upstream OddsPapi message -> what one /ws/stream client gets: our shaped fields plus the OddsPapi
    payload itself (odds and bookmakers cut down to the client's tickers / exchange), or None.
    `sub` None = all-data mode: every contract of the exchange."""
    tickers = sorted(sub.tickers) if sub else None
    out = svc.live_message(msg, exchange, None, tickers, sub.catalogue if sub else _catalogue_all_sports())
    if out is None:
        return None
    payload = msg.get("payload") or {}
    if out["type"] == "odds":
        ex = (payload.get("odds") or {}).get(exchange) or {}
        keep = {oid: o for oid, o in ex.items() if isinstance(o, dict) and svc.matches(oid, o, None, tickers)}
        payload = {**payload, "odds": {exchange: keep}}
    elif out["type"] == "bookmakers":
        payload = {**payload, "bookmakers": {exchange: (payload.get("bookmakers") or {}).get(exchange)}}
    out["event_ticker"] = sub.event_ticker if sub else None
    out["payload"] = payload
    return out


@router.websocket("/ws/stream")
async def stream(websocket: WebSocket, exchange: str = "kalshi", tickers: str | None = None, all: bool = True,
                 ctx: AppState = Depends(get_ws_ctx)):
    """Live feed for any set of exchange tickers, from any matches, on one connection.

    Connect: `ws://localhost:8000/ws/stream?exchange=kalshi` (optional `&tickers=A,B` to subscribe at once).
    Send: `{"action": "subscribe", "tickers": ["KX...-RDN", "KX...GAME-..."], "history": false, "history_limit": 100}`,
    `{"action": "unsubscribe", "tickers": [...]}`, `{"action": "list"}`, `{"action": "ping"}`.
    A ticker is a market ticker (one contract) or an event ticker (every contract of the match).
    While the client has no subscriptions it receives **every** match of the exchange (`all=false` turns that
    off); the first subscribe switches it to its tickers only, unsubscribing from everything switches back.
    Receive: welcome, subscribed + snapshot (per match), [history..., history_complete], then live
    odds / scores / clocks / fixtures / bookmakers for the subscribed tickers, heartbeat every 25 s, error.
    Each live message has our shaped fields and `payload` = the OddsPapi WebSocket payload for those tickers.
    """
    await websocket.accept()
    if exchange not in {e.value for e in Exchange}:
        await websocket.send_json({"type": "error", "message": f"Unknown exchange {exchange!r}. "
                                                               f"Valid: {sorted(e.value for e in Exchange)}"})
        return await websocket.close(code=1008)

    mgr = ctx.ticker_streams
    session = Session(exchange)
    lock = asyncio.Lock()

    async def send(obj: dict) -> None:
        async with lock:
            await websocket.send_json(obj)

    async def resolve(ticker: str) -> str:
        return await svc.resolve_fixture_id(ctx.oddspapi, exchange, ticker)  # cached in the service

    async def subscribe(raw: list, history: bool, history_limit: int | None) -> None:
        wanted = [t.strip().upper() for t in raw if isinstance(t, str) and t.strip()]
        if not wanted:
            return await send({"type": "error", "message": "subscribe needs a non-empty `tickers` list"})
        if session.ticker_count() + len(wanted) > MAX_STREAM_TICKERS:
            return await send({"type": "error", "message": f"At most {MAX_STREAM_TICKERS} tickers per connection"})
        groups: dict[str, list[str]] = {}
        for t in wanted:
            try:
                groups.setdefault(await resolve(t), []).append(t)
            except (svc.ContractNotFound, ProviderError) as exc:
                await send({"type": "error", "ticker": t, "message": str(exc), **ws_error_fields(exc)})
        if groups and not session.subs:
            mgr.receive_all(session, False)  # from now on only the subscribed tickers
        for fid, ts in groups.items():
            sub = session.subs.get(fid)
            is_new = sub is None
            if is_new:
                mgr.follow(session, fid)  # live updates queue up while the snapshot is fetched
            try:
                snap = await svc.snapshot(ctx.oddspapi, fid, exchange, None, ts)
            except (svc.ContractNotFound, ProviderError) as exc:
                if is_new:
                    mgr.unfollow(session, fid)
                await send({"type": "error", "fixtureId": fid, "tickers": ts, "message": f"snapshot failed: {exc}",
                             **ws_error_fields(exc)})
                continue
            f = snap["fixture"]
            if is_new:
                sub = FixtureSub(fid, f.get("exchange_fixture_id"), f.get("sport_id"),
                                 await svc.catalogue_for(ctx.oddspapi, f.get("sport_id")))
                session.subs[fid] = sub
            sub.tickers.update(ts)
            await send({"type": "subscribed", "fixtureId": fid, "event_ticker": sub.event_ticker, "tickers": ts,
                        "match_tickers": sorted(sub.tickers), "contracts_found": snap["contract_count"],
                        **({"note": "no live price for these tickers right now; updates are sent if OddsPapi "
                                    "starts pricing them"} if not snap["contract_count"] else {})})
            await send({"type": "snapshot", **snap})
            if history:
                ids = [c["odds_id"] for c in snap["contracts"]]
                if ids:
                    await _send_history(send, ctx, fid, exchange, ids[:svc.MAX_ODDS_IDS], history_limit, snap)
        if not session.subs and all:
            mgr.receive_all(session, True)  # every ticker failed: back to all data

    async def unsubscribe(raw: list) -> None:
        gone, missing = [], []
        for t in (x.strip().upper() for x in raw if isinstance(x, str) and x.strip()):
            fid = next((fid for fid, s in session.subs.items() if t in s.tickers), None)
            if fid is None:
                missing.append(t)
                continue
            session.subs[fid].tickers.discard(t)
            gone.append(t)
            if not session.subs[fid].tickers:
                del session.subs[fid]
                mgr.unfollow(session, fid)
        if not session.subs and all:
            mgr.receive_all(session, True)
        await send({"type": "unsubscribed", "tickers": gone, "not_subscribed": missing,
                    "remaining": session.ticker_count(), "mode": mode()})

    def mode() -> str:
        return "subscribed" if session.subs else ("all" if all else "idle")

    def listing() -> dict:
        return {"type": "subscriptions", "exchange": exchange, "mode": mode(),
                "matches": [{"fixtureId": fid, "event_ticker": s.event_ticker, "tickers": sorted(s.tickers)}
                            for fid, s in session.subs.items()]}

    async def reader() -> None:
        if tickers:
            await subscribe(svc.csv_list(tickers), False, None)
        while True:
            try:
                text = await websocket.receive_text()
            except (WebSocketDisconnect, RuntimeError):
                return
            try:
                cmd = json.loads(text)
                action = cmd.get("action") if isinstance(cmd, dict) else None
            except ValueError:
                cmd, action = {}, None
            if action == "subscribe":
                lim = cmd.get("history_limit")
                await subscribe(cmd.get("tickers") or [], bool(cmd.get("history")),
                                lim if isinstance(lim, int) and lim > 0 else None)
            elif action == "unsubscribe":
                await unsubscribe(cmd.get("tickers") or [])
            elif action == "list":
                await send(listing())
            elif action == "ping":
                await send({"type": "pong"})
            else:
                await send({"type": "error", "message": 'Send JSON like {"action": "subscribe", "tickers": [...]}; '
                                                        "actions: subscribe, unsubscribe, list, ping"})

    feed = await mgr.attach(session)
    if all and not tickers:
        mgr.receive_all(session, True)
    task = asyncio.create_task(reader())
    try:
        await send({"type": "welcome", "exchange": exchange, "session": session.id, "mode": mode() if not tickers
                    else "subscribing", "actions": ["subscribe", "unsubscribe", "list", "ping"],
                    "note": ("no subscriptions yet: you receive every match of this exchange; send a subscribe "
                             "message to receive only your tickers") if all and not tickers else None,
                    "upstream": feed.stream.status()})
        while not task.done():
            getter = asyncio.create_task(session.queue.get())
            done, _ = await asyncio.wait({getter, task}, timeout=HEARTBEAT_SEC, return_when=asyncio.FIRST_COMPLETED)
            if getter not in done:
                getter.cancel()
                if task in done:
                    break
                await send({"type": "heartbeat", "mode": mode(), "tickers": session.ticker_count(), "dropped": session.dropped,
                            "upstream": feed.stream.status()})
                continue
            msg = getter.result()
            sub = session.subs.get(msg.get("fixtureId") or "")
            if sub:
                out = _stream_message(msg, sub, exchange)
            elif not session.subs and all:  # all-data mode
                out = _stream_message(msg, None, exchange)
            else:
                out = None
            if out:
                await send(out)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await mgr.detach(session)


@router.get("/ws/stream/status", summary="Open /ws/stream upstream connections")
async def stream_status(ctx: AppState = Depends(get_ctx)):
    """One entry per exchange: connected clients, matches and tickers followed, OddsPapi connection state."""
    return ctx.ticker_streams.status()
