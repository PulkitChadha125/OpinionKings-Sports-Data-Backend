"""One match / one contract on one exchange, shaped for checking against the exchange's own site.

Used by the `/contracts/*` REST endpoints and the `/ws/contract` WebSocket.

Identifiers
- OddsPapi fixture id: `id1000021072083178`
- Exchange ticker: Kalshi event `KXSRBSLGAME-26DEC07RDNIMT`, market `KXSRBSLGAME-26DEC07RDNIMT-RDN`
  (OddsPapi `bookmakerFixtureId` / `bookmakerMarketId` / `bookmakerOutcomeId` without `:yes`)
- Contract (odds id): `{fixtureId}:{exchange}:{outcomeId}:{playerId}`, e.g. `id1000021072083178:kalshi:101:0`

Prediction-market prices (verified against Kalshi's own API on 2026-12-07):
- `yes_ask` = best back `cents` = price to buy Yes
- `yes_bid` = 1 - best lay `cents` (lay cents = price to buy No)
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any

from app.providers.oddspapi import OddsPapiClient
from app.services.master_contract import _market_cache, _outcome_catalogue
from app.services.normalize import as_list, extract_result_score

FIXTURE_ID_RE = re.compile(r"^id\d+$")
MAX_ODDS_IDS = 50
KALSHI_SIDE_SERIES = ("SPREAD", "TOTAL")  # Kalshi series that belong to a GAME event


class ContractNotFound(Exception):
    pass


def ms_to_iso(ms: Any) -> str | None:
    if not isinstance(ms, (int, float)) or ms <= 0:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def _sub(d: Any, key: str) -> dict:
    v = d.get(key) if isinstance(d, dict) else None
    return v if isinstance(v, dict) else {}


# --- shared vendor-call caches -------------------------------------------------------------------
# Many WebSocket clients subscribing at once would each make the same OddsPapi calls and hit its rate limit
# (10 req/s on odds, 200/min elsewhere; seen as 429s in the 2026-12-07 stress test). So:
#  - ticker -> fixture id is cached (the mapping never changes for a match), LRU-bounded;
#  - the odds snapshot of a (fixture, exchange) is fetched once for all callers that ask at the same time
#    and reused for ODDS_CACHE_SEC.
ODDS_CACHE_SEC = 1.0
_FIXTURE_ID_CACHE_SIZE = 5000
_fixture_ids: OrderedDict[str, str] = OrderedDict()
_odds_cache: dict[str, tuple[float, Any]] = {}
_odds_inflight: dict[str, asyncio.Future] = {}


def clear_caches() -> None:
    _fixture_ids.clear()
    _odds_cache.clear()


async def fixture_odds_shared(client: OddsPapiClient, fixture_id: str, exchange: str) -> Any:
    key = f"{fixture_id}|{exchange}"
    hit = _odds_cache.get(key)
    if hit and time.monotonic() - hit[0] < ODDS_CACHE_SEC:
        return hit[1]
    pending = _odds_inflight.get(key)
    if pending is not None:
        return await asyncio.shield(pending)
    fut: asyncio.Future = asyncio.get_running_loop().create_future()
    _odds_inflight[key] = fut
    try:
        payload = await client.fixture_odds(fixture_id, bookmakers=[exchange])
    except BaseException as exc:
        fut.set_exception(exc)
        fut.exception()  # mark retrieved when nobody else was waiting
        raise
    else:
        fut.set_result(payload)
        now = time.monotonic()
        _odds_cache[key] = (now, payload)
        if len(_odds_cache) > 500:  # drop expired entries
            for k in [k for k, (t, _) in _odds_cache.items() if now - t >= ODDS_CACHE_SEC]:
                _odds_cache.pop(k, None)
        return payload
    finally:
        _odds_inflight.pop(key, None)


def csv_list(value: str | None) -> list[str]:
    return [v.strip() for v in re.split(r"[,\s]+", value or "") if v.strip()]


# --- identifiers -------------------------------------------------------------

def _ticker_candidates(ident: str, exchange: str) -> list[str]:
    """A contract/market ticker -> the event ticker that OddsPapi maps (drop ':yes', then the last '-PART')."""
    out: list[str] = []
    base = ident.split(":", 1)[0]
    for c in (ident, base, base.rsplit("-", 1)[0] if "-" in base else None):
        if not c:
            continue
        for v in ((c, c.upper()) if exchange.startswith("kalshi") else (c,)):
            if v not in out:
                out.append(v)
    if exchange.startswith("kalshi"):
        # OddsPapi maps only the match's GAME event; spread/total events share its date+teams part:
        # KXSAUDIPLSPREAD-26DEC07ABHAKH(-ABH2) -> KXSAUDIPLGAME-26DEC07ABHAKH
        for c in list(out):
            series, _, rest = c.upper().partition("-")
            for kind in KALSHI_SIDE_SERIES:
                if rest and series.endswith(kind):
                    game = f"{series[:-len(kind)]}GAME-{rest.split('-', 1)[0]}"
                    if game not in out:
                        out.append(game)
    return out


async def resolve_fixture_id(client: OddsPapiClient, exchange: str, ident: str) -> str:
    """OddsPapi fixture id, or an exchange ticker (event, market or contract) -> OddsPapi fixture id."""
    ident = (ident or "").strip()
    if FIXTURE_ID_RE.match(ident):
        return ident
    ckey = f"{exchange}|{ident.upper()}"
    if ckey in _fixture_ids:
        _fixture_ids.move_to_end(ckey)
        return _fixture_ids[ckey]
    candidates = _ticker_candidates(ident, exchange)
    rows = as_list(await client.fixtures_by_bookmaker_ids(exchange, candidates))
    for c in candidates:
        for r in rows:
            if r.get("bookmakerFixtureId") == c and r.get("fixtureId"):
                _fixture_ids[ckey] = str(r["fixtureId"])
                while len(_fixture_ids) > _FIXTURE_ID_CACHE_SIZE:
                    _fixture_ids.popitem(last=False)
                return _fixture_ids[ckey]
    raise ContractNotFound(
        f"No OddsPapi fixture found for {exchange} id {ident!r}. Use the match's main event ticker "
        f"(e.g. Kalshi KX...GAME-...) or the OddsPapi fixture id.")


async def resolve_target(client: OddsPapiClient, exchange: str, fixture: str | None,
                         odds_ids: list[str], tickers: list[str]) -> str:
    """Fixture id from whichever identifier was given."""
    if fixture:
        return await resolve_fixture_id(client, exchange, fixture)
    if odds_ids:
        return odds_ids[0].split(":", 1)[0]
    if tickers:
        return await resolve_fixture_id(client, exchange, tickers[0])
    raise ValueError("Give `fixture` (OddsPapi fixture id or exchange ticker), `odds_ids` or `ticker`")


def validate_odds_ids(odds_ids: list[str], fixture_id: str, exchange: str) -> None:
    if len(odds_ids) > MAX_ODDS_IDS:
        raise ValueError(f"At most {MAX_ODDS_IDS} odds_ids per request")
    prefix = f"{fixture_id}:{exchange}:"
    bad = [o for o in odds_ids if not o.startswith(prefix)]
    if bad:
        raise ValueError(f"odds_ids must start with {prefix!r} (format fixtureId:exchange:outcomeId:playerId); "
                         f"got {bad[:3]}")


# --- shaping -------------------------------------------------------------------

async def catalogue_for(client: OddsPapiClient, sport_id: int | None, outcome_ids: set[int] = frozenset()) -> dict:
    """Market/outcome names by outcomeId. Cached per sport; outcomes added after the cache was built are
    fetched on demand (the catalogue grows during the day)."""
    if not sport_id:
        return {}
    cat = await _outcome_catalogue(client, sport_id)
    missing = [o for o in outcome_ids if o is not None and o not in cat]
    if missing:
        for m in as_list(await client.markets_by_outcomes(missing)):
            for o in m.get("outcomes") or []:
                cat[o.get("outcomeId")] = {**m, "outcomeName": o.get("outcomeName")}
        _market_cache[sport_id] = cat
    return cat


def fixture_summary(payload: dict, exchange: str) -> dict:
    status, sport, tour = _sub(payload, "status"), _sub(payload, "sport"), _sub(payload, "tournament")
    parts, clock = _sub(payload, "participants"), _sub(payload, "clock")
    scores = payload.get("scores") if isinstance(payload.get("scores"), dict) else {}
    home_score, away_score = extract_result_score(scores)
    bm = _sub(_sub(payload, "bookmakers"), exchange)
    start = payload.get("startTime")
    return {
        "fixture_id": payload.get("fixtureId"),
        "sport_id": sport.get("sportId"), "sport_name": sport.get("sportName"),
        "tournament_id": tour.get("tournamentId"), "tournament_name": tour.get("tournamentName"),
        "category_name": tour.get("categoryName"),
        "home": parts.get("participant1Name"), "away": parts.get("participant2Name"),
        "start_time_utc": datetime.fromtimestamp(start, tz=timezone.utc).isoformat() if isinstance(start, (int, float)) else None,
        "status_id": status.get("statusId"), "status_name": status.get("statusName"), "live": status.get("live"),
        "score": {"home": home_score, "away": away_score},
        "period_scores": {k: {"home": v.get("participant1Score"), "away": v.get("participant2Score"),
                              "updated_at": v.get("updatedAt")}
                          for k, v in scores.items() if isinstance(v, dict) and k != "result"},
        "score_updated_at": _sub(scores, "result").get("updatedAt"),
        "clock": {k: clock.get(k) for k in ("currentPeriod", "currentTime", "remainingTime",
                                            "remainingTimeInPeriod", "stopped", "updatedAt")} if clock else None,
        "exchange": exchange,
        "exchange_fixture_id": bm.get("bookmakerFixtureId"),
        "exchange_url": bm.get("fixturePath"),
        "exchange_has_odds": bm.get("hasOdds"), "exchange_suspended": bm.get("suspended"),
        "exchange_stale_odds": bm.get("staleOdds"),
        "external_ids": payload.get("externalProviders"),
    }


def contract_view(odds_id: str, o: dict, catalogue: dict) -> dict:
    meta = o.get("meta") if isinstance(o.get("meta"), dict) else {}
    back, lay = meta.get("back") or [], meta.get("lay") or []
    b0, l0 = (back[0] if back else {}), (lay[0] if lay else {})
    mk = catalogue.get(o.get("outcomeId"), {})
    bo = o.get("bookmakerOutcomeId") or ""
    ticker, _, side = bo.partition(":")
    price = o.get("price")
    lay_cents = l0.get("cents")
    return {
        "odds_id": odds_id,
        "exchange": o.get("bookmaker") or (odds_id.split(":")[1] if odds_id.count(":") >= 3 else None),
        "ticker": ticker or None, "side": side or None,
        "bookmaker_market_id": o.get("bookmakerMarketId"), "bookmaker_outcome_id": o.get("bookmakerOutcomeId"),
        "market_id": o.get("marketId"), "market_name": mk.get("marketName"), "market_type": mk.get("marketType"),
        "period": mk.get("period"), "handicap": mk.get("handicap"),
        "outcome_id": o.get("outcomeId"), "outcome_name": mk.get("outcomeName"), "player_id": o.get("playerId"),
        "active": o.get("active"), "market_active": o.get("marketActive"), "main_line": o.get("mainLine"),
        "yes_bid": round(1 - lay_cents, 4) if isinstance(lay_cents, (int, float)) else None,
        "yes_ask": b0.get("cents"),
        "price": price,
        "implied_probability": round(1 / price, 4) if isinstance(price, (int, float)) and price > 0 else None,
        "back_cents": b0.get("cents"), "back_size": b0.get("size"),
        "lay_cents": lay_cents, "lay_size": l0.get("size"),
        "back_levels": back, "lay_levels": lay,
        "limit": o.get("limit"),
        "changed_at_utc": ms_to_iso(o.get("changedAt")),
        "bookmaker_changed_at_utc": ms_to_iso(o.get("bookmakerChangedAt")),
    }


def matches(odds_id: str, o: dict, odds_ids: set[str] | None, tickers: list[str] | None) -> bool:
    """No filter -> everything. Otherwise the odds id is listed, or a ticker equals the contract's
    market ticker, its event (bookmakerMarketId) or its outcome id."""
    if not odds_ids and not tickers:
        return True
    if odds_ids and odds_id in odds_ids:
        return True
    if tickers:
        bo = (o.get("bookmakerOutcomeId") or "").upper()
        bm = (o.get("bookmakerMarketId") or "").upper()
        for t in tickers:
            t = t.upper()
            if t in (bo, bo.split(":", 1)[0], bm):
                return True
    return False


def _sort_key(c: dict):
    return (c["market_name"] or "~", str(c["handicap"]), str(c["outcome_name"]), c["odds_id"])


def select_contracts(exchange_odds: dict, odds_ids: set[str] | None, tickers: list[str] | None,
                     catalogue: dict, active_only: bool = False) -> list[dict]:
    rows = [contract_view(oid, o, catalogue) for oid, o in (exchange_odds or {}).items()
            if isinstance(o, dict) and matches(oid, o, odds_ids, tickers) and (o.get("active") or not active_only)]
    return sorted(rows, key=_sort_key)


# --- REST building blocks ------------------------------------------------------

async def snapshot(client: OddsPapiClient, fixture_id: str, exchange: str, odds_ids: list[str] | None = None,
                   tickers: list[str] | None = None, active_only: bool = False) -> dict:
    payload = await fixture_odds_shared(client, fixture_id, exchange)
    if not isinstance(payload, dict) or not payload.get("fixtureId"):
        raise ContractNotFound(f"OddsPapi has no fixture {fixture_id}")
    ex_odds = _sub(_sub(payload, "odds"), exchange)
    outcome_ids = {o.get("outcomeId") for o in ex_odds.values() if isinstance(o, dict)}
    catalogue = await catalogue_for(client, _sub(payload, "sport").get("sportId"), outcome_ids)
    rows = select_contracts(ex_odds, set(odds_ids or ()) or None, tickers or None, catalogue, active_only)
    return {
        "fixture": fixture_summary(payload, exchange),
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "contract_count": len(rows),
        "contracts": rows,
    }


def _history_rows(raw_rows: Any, since_ms: int | None, limit: int | None) -> tuple[int, list[dict]]:
    items = raw_rows.values() if isinstance(raw_rows, dict) else (raw_rows or [])
    rows = sorted((r for r in items if isinstance(r, dict)), key=lambda r: r.get("changedAt") or 0)
    total = len(rows)
    if since_ms:
        rows = [r for r in rows if (r.get("changedAt") or 0) >= since_ms]
    if limit:
        rows = rows[-limit:]
    out = []
    for r in rows:
        price = r.get("price")
        out.append({
            "changed_at_utc": ms_to_iso(r.get("changedAt")), "changed_at_ms": r.get("changedAt"),
            "price": price,
            "implied_probability": round(1 / price, 4) if isinstance(price, (int, float)) and price > 0 else None,
            "active": r.get("active"), "market_active": r.get("marketActive"), "limit": r.get("limit"),
            "bookmaker_changed_at_utc": ms_to_iso(r.get("bookmakerChangedAt")),
        })
    return total, out


def _line(v: Any) -> dict | None:
    if not isinstance(v, dict):
        return None
    price = v.get("price")
    return {"price": price,
            "implied_probability": round(1 / price, 4) if isinstance(price, (int, float)) and price > 0 else None,
            "changed_at_utc": ms_to_iso(v.get("changedAt"))}


async def history(client: OddsPapiClient, fixture_id: str, exchange: str, odds_ids: list[str] | None = None,
                  tickers: list[str] | None = None, since_ms: int | None = None, limit: int | None = None,
                  snap: dict | None = None) -> dict:
    """Current state + opening/closing line + every price change for the selected contracts.
    OddsPapi history rows carry price/limit/active only, no order-book depth (so no bid)."""
    snap = snap or await snapshot(client, fixture_id, exchange, odds_ids, tickers)
    ids = list(dict.fromkeys((odds_ids or []) + [c["odds_id"] for c in snap["contracts"]]))
    if not ids:
        raise ContractNotFound("No contract matches odds_ids/ticker on this match")
    if len(ids) > MAX_ODDS_IDS:
        raise ValueError(f"{len(ids)} contracts selected; history is limited to {MAX_ODDS_IDS}. "
                         f"Narrow it with a market ticker or odds_ids")
    hist, clv = await asyncio.gather(client.odds_historical(fixture_id, bookmaker=exchange, odds_ids=ids),
                                     client.odds_clv(fixture_id, bookmakers=[exchange], odds_ids=ids))
    hist_odds = _sub(_sub(hist, "odds"), exchange)
    clv_odds = _sub(_sub(clv, "odds"), exchange)
    current = {c["odds_id"]: c for c in snap["contracts"]}
    out = []
    for oid in ids:
        total, rows = _history_rows(hist_odds.get(oid), since_ms, limit)
        c = current.get(oid) or {"odds_id": oid}
        out.append({**c,
                    "opening": _line(_sub(clv_odds, oid).get("olv")),
                    "closing": _line(_sub(clv_odds, oid).get("clv")),
                    "history_total": total, "history_returned": len(rows), "history": rows})
    return {"fixture": snap["fixture"], "fetched_at_utc": snap["fetched_at_utc"], "contracts": out}


# --- live (WebSocket) ------------------------------------------------------------

def live_message(msg: dict, exchange: str, odds_ids: set[str] | None, tickers: list[str] | None,
                 catalogue: dict) -> dict | None:
    """Turn an upstream OddsPapi message into what /ws/contract sends, or None if it isn't for this subscriber."""
    channel, payload, ts = msg.get("type"), msg.get("payload") or {}, msg.get("ts")
    base = {"type": channel, "fixtureId": msg.get("fixtureId"), "ts": ts,
            "delay_ms": round(time.time() * 1000 - ts) if isinstance(ts, (int, float)) else None}
    if channel == "odds":
        rows = select_contracts(_sub(_sub(payload, "odds"), exchange), odds_ids, tickers, catalogue)
        return {**base, "contracts": rows} if rows else None
    if channel == "bookmakers":
        bm = _sub(_sub(payload, "bookmakers"), exchange)
        return {**base, "exchange": bm} if bm else None
    if channel == "scores":
        scores = payload.get("scores", payload)
        home, away = extract_result_score(scores)
        return {**base, "score": {"home": home, "away": away}, "scores": scores}
    if channel == "clocks":
        return {**base, "clock": payload.get("clock")}
    if channel == "fixtures":
        return {**base, "status": payload.get("status"), "payload": payload}
    return {**base, "payload": payload}
