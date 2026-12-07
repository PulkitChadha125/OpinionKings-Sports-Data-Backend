"""MasterContract.csv: one row per tradable contract (one outcome of one market of one fixture
on one exchange) that OddsPapi lists.

How it is built:
1. `/fixtures` per sport, filtered to the chosen exchanges (one call per sport).
2. Keep fixtures that are not finished/cancelled and where at least one chosen exchange has `hasOdds`.
3. `/fixtures/odds` per fixture (OddsPapi has no bulk endpoint for all markets; `/fixtures/odds/main`
   only returns main lines). Requests are paced under the 10 req/s odds limit.
4. `/markets?sportId=` once per sport (cached) to turn marketId/outcomeId into names, type, period, line.

The odds id `fixtureId:bookmaker:outcomeId:playerId` is the contract's primary key (`odds_id`).

Rows are streamed to disk (memory stays flat). Writing is scoped: rows for the (exchange, sport) pairs of this run are replaced, rows for other
exchanges/sports already in the file are kept. `replace_all=True` rewrites the whole file.
"""

from __future__ import annotations

import asyncio
import csv
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.providers.base import ProviderError
from app.providers.oddspapi import OddsPapiClient
from app.services.normalize import as_list

log = logging.getLogger("app.master_contract")

COLUMNS = [
    # contract identity
    "odds_id", "exchange", "fixture_id",
    # fixture
    "sport_id", "sport_name", "tournament_id", "tournament_name", "category_name", "season_name",
    "start_time_utc", "status_id", "status_name", "home", "away",
    # the fixture on the exchange
    "bookmaker_fixture_id", "fixture_path", "fixture_has_odds", "stale_odds", "suspended",
    # market / outcome (from OddsPapi /markets catalogue)
    "market_id", "market_type", "market_name", "period", "handicap", "player_prop",
    "outcome_id", "outcome_name", "player_id",
    # exchange-native ids (Kalshi ticker parts, Polymarket token ids, ...)
    "bookmaker_market_id", "bookmaker_outcome_id", "bookmaker_lay_outcome_id",
    # state and price
    "active", "market_active", "main_line",
    "price", "implied_probability", "price_american", "price_fractional", "limit",
    "best_back_price", "best_back_cents", "best_back_size",
    "best_lay_price", "best_lay_cents", "best_lay_size",
    "back_levels", "lay_levels",
    # timestamps
    "changed_at_utc", "bookmaker_changed_at_utc", "fetched_at_utc",
]

FINISHED_STATUS_IDS = {2, 3, 4}  # finished, cancelled, removed
ODDS_MIN_INTERVAL_SEC = 0.12     # ~8 req/s, under OddsPapi's 10 req/s odds limit
ODDS_CONCURRENCY = 6

_market_cache: dict[int, dict[int, dict]] = {}   # sportId -> outcomeId -> {market..., outcomeName}
_write_lock = asyncio.Lock()


class MasterContractBusy(Exception):
    pass


def _ms_to_iso(ms: Any) -> str:
    if not ms:
        return ""
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return ""


def _s_to_iso(sec: Any) -> str:
    if not sec:
        return ""
    try:
        return datetime.fromtimestamp(int(sec), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return str(sec)


def _sub(d: Any, key: str) -> dict:
    v = d.get(key) if isinstance(d, dict) else None
    return v if isinstance(v, dict) else {}


async def _outcome_catalogue(client: OddsPapiClient, sport_id: int) -> dict[int, dict]:
    if sport_id in _market_cache:
        return _market_cache[sport_id]
    by_outcome: dict[int, dict] = {}
    for m in as_list(await client.markets(sport_id)):
        for o in m.get("outcomes") or []:
            by_outcome[o.get("outcomeId")] = {**m, "outcomeName": o.get("outcomeName")}
    _market_cache[sport_id] = by_outcome
    return by_outcome


def _contract_rows(payload: dict, exchanges: set[str], catalogue: dict[int, dict], fetched_at: str) -> list[dict]:
    status, sport, tour = _sub(payload, "status"), _sub(payload, "sport"), _sub(payload, "tournament")
    season, parts = _sub(payload, "season"), _sub(payload, "participants")
    base = {
        "fixture_id": payload.get("fixtureId"),
        "sport_id": sport.get("sportId"), "sport_name": sport.get("sportName"),
        "tournament_id": tour.get("tournamentId"), "tournament_name": tour.get("tournamentName"),
        "category_name": tour.get("categoryName"), "season_name": season.get("seasonName"),
        "start_time_utc": _s_to_iso(payload.get("startTime")),
        "status_id": status.get("statusId"), "status_name": status.get("statusName"),
        "home": parts.get("participant1Name"), "away": parts.get("participant2Name"),
        "fetched_at_utc": fetched_at,
    }
    rows = []
    for exchange, contracts in (_sub(payload, "odds")).items():
        if exchange not in exchanges or not isinstance(contracts, dict):
            continue
        bm = _sub(_sub(payload, "bookmakers"), exchange)
        for odds_id, c in contracts.items():
            meta = c.get("meta") or {}
            back, lay = meta.get("back") or [], meta.get("lay") or []
            best_back, best_lay = (back[0] if back else {}), (lay[0] if lay else {})
            mk = catalogue.get(c.get("outcomeId"), {})
            price = c.get("price")
            rows.append({
                **base,
                "odds_id": odds_id, "exchange": exchange,
                "bookmaker_fixture_id": bm.get("bookmakerFixtureId"), "fixture_path": bm.get("fixturePath"),
                "fixture_has_odds": bm.get("hasOdds"), "stale_odds": bm.get("staleOdds"),
                "suspended": bm.get("suspended"),
                "market_id": c.get("marketId"), "market_type": mk.get("marketType"),
                "market_name": mk.get("marketName"), "period": mk.get("period"),
                "handicap": mk.get("handicap"), "player_prop": mk.get("playerProp"),
                "outcome_id": c.get("outcomeId"), "outcome_name": mk.get("outcomeName"),
                "player_id": c.get("playerId"),
                "bookmaker_market_id": c.get("bookmakerMarketId"),
                "bookmaker_outcome_id": c.get("bookmakerOutcomeId"),
                "bookmaker_lay_outcome_id": meta.get("bookmakerLayOutcomeId"),
                "active": c.get("active"), "market_active": c.get("marketActive"), "main_line": c.get("mainLine"),
                "price": price,
                "implied_probability": round(1 / price, 4) if isinstance(price, (int, float)) and price > 0 else "",
                "price_american": c.get("priceAmerican"), "price_fractional": c.get("priceFractional"),
                "limit": c.get("limit"),
                "best_back_price": best_back.get("price"), "best_back_cents": best_back.get("cents"),
                "best_back_size": best_back.get("size"),
                "best_lay_price": best_lay.get("price"), "best_lay_cents": best_lay.get("cents"),
                "best_lay_size": best_lay.get("size"),
                "back_levels": json.dumps(back, separators=(",", ":")) if back else "",
                "lay_levels": json.dumps(lay, separators=(",", ":")) if lay else "",
                "changed_at_utc": _ms_to_iso(c.get("changedAt")),
                "bookmaker_changed_at_utc": _ms_to_iso(c.get("bookmakerChangedAt")),
            })
    return rows


async def _fixtures_for_sport(client: OddsPapiClient, sport_id: int, exchanges: list[str], status: str) -> list[dict]:
    if status == "live":
        data = await client.fixtures_live(sport_id=sport_id, bookmakers=exchanges)
    else:
        data = await client.fixtures(sport_id=sport_id, status_id=0 if status == "upcoming" else None,
                                     bookmakers=exchanges)
    keep = []
    for f in as_list(data):
        if _sub(f, "status").get("statusId") in FINISHED_STATUS_IDS:
            continue
        bms = _sub(f, "bookmakers")
        if any(_sub(bms, ex).get("hasOdds") for ex in exchanges):
            keep.append(f)
    return keep


def _open_writer(path: Path):
    fh = path.open("w", newline="", encoding="utf-8")
    w = csv.DictWriter(fh, fieldnames=COLUMNS, extrasaction="ignore")
    w.writeheader()
    return fh, w


async def build_master_contract(client: OddsPapiClient, path: Path, exchanges: list[str], sport_ids: list[int],
                                status: str = "all", max_fixtures: int | None = None,
                                replace_all: bool = False) -> dict:
    """Streams rows to disk as each fixture's odds arrive, so memory stays flat (a full build is
    ~270k rows / ~250 MB; holding it all in memory peaked well over 1 GB)."""
    if _write_lock.locked():
        raise MasterContractBusy("A MasterContract build is already running")
    async with _write_lock:
        started = time.perf_counter()
        fetched_at = datetime.now(timezone.utc).isoformat()
        ex_set = set(exchanges)
        errors: list[dict] = []
        per_sport: dict[int, dict] = {}
        by_exchange: dict[str, int] = {}

        path.parent.mkdir(parents=True, exist_ok=True)
        new_tmp = path.with_suffix(".new.tmp")
        final_tmp = path.with_suffix(".csv.tmp")

        sem = asyncio.Semaphore(ODDS_CONCURRENCY)
        pace = asyncio.Lock()
        last_start = [0.0]

        new_fh, new_writer = _open_writer(new_tmp)
        try:
            async def fetch_and_write(fixture_id: str, catalogue: dict[int, dict]) -> int:
                async with sem:
                    async with pace:
                        wait = ODDS_MIN_INTERVAL_SEC - (time.perf_counter() - last_start[0])
                        if wait > 0:
                            await asyncio.sleep(wait)
                        last_start[0] = time.perf_counter()
                    try:
                        payload = await client.fixture_odds(fixture_id, bookmakers=exchanges)
                    except ProviderError as exc:
                        errors.append({"fixture_id": fixture_id, "status": exc.status, "message": exc.message})
                        return 0
                if not isinstance(payload, dict):
                    return 0
                rows = _contract_rows(payload, ex_set, catalogue, fetched_at)
                new_writer.writerows(rows)  # sync write, no await: safe between tasks
                for r in rows:
                    by_exchange[r["exchange"]] = by_exchange.get(r["exchange"], 0) + 1
                return len(rows)

            for sport_id in sport_ids:
                try:
                    fixtures = await _fixtures_for_sport(client, sport_id, exchanges, status)
                    catalogue = await _outcome_catalogue(client, sport_id)
                except ProviderError as exc:
                    errors.append({"sport_id": sport_id, "status": exc.status, "message": exc.message})
                    continue
                if max_fixtures:
                    fixtures = fixtures[:max_fixtures]
                counts = await asyncio.gather(*(fetch_and_write(f["fixtureId"], catalogue) for f in fixtures))
                per_sport[sport_id] = {"fixtures_scanned": len(fixtures), "contracts": sum(counts)}
                del fixtures
        finally:
            new_fh.close()

        # Final file = previous rows outside this run's scope + this run's rows. Both streamed.
        kept = 0
        scope = {(ex, str(s)) for ex in exchanges for s in per_sport}
        try:
            out_fh, out_writer = _open_writer(final_tmp)
            with out_fh:
                if not replace_all and path.exists():
                    with path.open(newline="", encoding="utf-8") as old:
                        for r in csv.DictReader(old):
                            if (r.get("exchange"), r.get("sport_id")) not in scope:
                                out_writer.writerow(r)
                                kept += 1
                with new_tmp.open(newline="", encoding="utf-8") as new:
                    reader = csv.reader(new)
                    next(reader, None)  # header
                    csv.writer(out_fh).writerows(reader)
            os.replace(final_tmp, path)  # PermissionError on Windows if the CSV is open in Excel
        finally:
            new_tmp.unlink(missing_ok=True)
            final_tmp.unlink(missing_ok=True)

        written = sum(by_exchange.values())
        duration = time.perf_counter() - started
        log.info("MasterContract build done in %.1f s (%d min %02d s): %d contracts written, %d rows in file, "
                 "%d errors -> %s", duration, int(duration // 60), int(duration % 60), written, kept + written,
                 len(errors), path.resolve())
        return {
            "file": str(path.resolve()),
            "contracts_written_this_run": written,
            "rows_kept_from_previous_file": kept,
            "total_rows_in_file": kept + written,
            "by_exchange": by_exchange,
            "by_sport": per_sport,
            "errors": errors[:50],
            "error_count": len(errors),
            "duration_sec": round(duration, 1),
            "fetched_at_utc": fetched_at,
        }
