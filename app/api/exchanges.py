"""Per-exchange data endpoints (Kalshi, Polymarket, ProphetX, ...).

All exchange data comes through OddsPapi, which aggregates prediction-market
exchanges as "bookmakers". These endpoints wrap it so the frontend / Swagger
users can pick an exchange from a dropdown and fetch its data.
"""

import asyncio
import csv
from enum import Enum
from pathlib import Path as FsPath

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import FileResponse

from app.api.deps import get_ctx, provider_http_error
from app.providers.base import ProviderError
from app.services.master_contract import (COLUMNS, CursorError, MasterContractBusy, build_master_contract,
                                         query_master_contract)
from app.services.normalize import as_list, parse_oddspapi_fixture
from app.state import AppState
from app.api import tags

router = APIRouter(prefix="/exchanges", tags=[tags.ODDSPAPI_EXCHANGES])


class Exchange(str, Enum):
    """OddsPapi bookmaker slugs for prediction-market exchanges."""
    kalshi = "kalshi"
    polymarket = "polymarket"
    polymarket_us = "polymarket.us"
    prophetx = "prophetx"
    limitless = "limitless-ex"
    novig = "novig.us"
    gemini = "gemini"
    myriad = "myriad"
    robinhood = "robinhood"
    crypto_com = "crypto.com"
    draftkings_predictions = "draftkings-predictions"
    betfair_exchange = "betfair-ex"
    matchbook = "matchbook"
    fourcasters = "4casters"
    overtime = "overtime.io"


class Sport(int, Enum):
    """Common OddsPapi sport ids. Cricket's id: call GET /exchanges/sports."""
    soccer = 10
    basketball = 11
    american_football = 14


EXCHANGE_PATH = Path(..., description="Exchange (OddsPapi bookmaker slug)", examples=["kalshi"])
FIXTURE_PATH = Path(..., description="OddsPapi fixture id", examples=["id1000001761300517"])


@router.get("/sports", summary="List all sports (find the cricket sportId here)")
async def list_sports(ctx: AppState = Depends(get_ctx)):
    """Returns OddsPapi's sport catalogue. Use the `sportId` values in the other endpoints."""
    try:
        return await ctx.oddspapi.sports()
    except ProviderError as exc:
        raise provider_http_error(exc)


@router.get("", summary="List supported exchanges and their metadata")
async def list_exchanges(ctx: AppState = Depends(get_ctx)):
    """Metadata (name, flags such as `staleOdds`) for every exchange in the `Exchange` enum."""
    try:
        return await ctx.oddspapi.bookmakers([e.value for e in Exchange])
    except ProviderError as exc:
        raise provider_http_error(exc)


@router.get("/{exchange}/fixtures", summary="Fixtures listed on an exchange")
async def exchange_fixtures(
    exchange: Exchange = EXCHANGE_PATH,
    sport_id: int = Query(Sport.soccer.value, description="OddsPapi sportId (10 soccer, 11 basketball, 14 NFL; "
                                                          "cricket: see /exchanges/sports)"),
    tournament_id: int | None = Query(None, description="Optional OddsPapi tournamentId"),
    status: str = Query("all", pattern="^(all|upcoming|live)$", description="all | upcoming | live"),
    raw: bool = Query(False, description="Return the vendor payload untouched"),
    ctx: AppState = Depends(get_ctx),
):
    """Matches that have markets on the chosen exchange.

    Example: `GET /exchanges/kalshi/fixtures?sport_id=10&status=upcoming`
    """
    try:
        if status == "live":
            data = await ctx.oddspapi.fixtures_live(sport_id=sport_id, bookmakers=[exchange.value])
        else:
            data = await ctx.oddspapi.fixtures(sport_id=sport_id, tournament_id=tournament_id,
                                               status_id=0 if status == "upcoming" else None,
                                               bookmakers=[exchange.value])
    except ProviderError as exc:
        raise provider_http_error(exc)
    if raw:
        return data
    return [f for f in (parse_oddspapi_fixture(r) for r in as_list(data)) if f]


@router.get("/{exchange}/fixtures/{fixture_id}/odds", summary="Prices for a fixture on an exchange")
async def exchange_fixture_odds(exchange: Exchange = EXCHANGE_PATH, fixture_id: str = FIXTURE_PATH,
                                ctx: AppState = Depends(get_ctx)):
    """Current odds/prices for every market of this fixture on the exchange
    (`odds[exchange][oddsId]`). Exchanges also carry back/lay ladders and liquidity.

    Example: `GET /exchanges/polymarket/fixtures/id1000001761300517/odds`
    """
    try:
        return await ctx.oddspapi.fixture_odds(fixture_id, bookmakers=[exchange.value])
    except ProviderError as exc:
        raise provider_http_error(exc)


@router.get("/{exchange}/mapping", summary="Map OddsPapi fixtures to the exchange's own ids")
async def exchange_mapping(
    exchange: Exchange = EXCHANGE_PATH,
    fixture_ids: str = Query(..., description="Comma-separated OddsPapi fixture ids",
                             examples=["id1000001761300517"]),
    ctx: AppState = Depends(get_ctx),
):
    """Returns the exchange-native identifier (e.g. Kalshi event ticker, Polymarket market slug)
    for each fixture - this is how a match is linked to its tradable contract.

    Example: `GET /exchanges/kalshi/mapping?fixture_ids=id1000001761300517`
    """
    try:
        return await ctx.oddspapi.fixtures_mapping(exchange.value, [f.strip() for f in fixture_ids.split(",")])
    except ProviderError as exc:
        raise provider_http_error(exc)


def _csv_list(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


@router.post("/master-contract", summary="Build MasterContract.csv: every contract listed on the exchanges")
async def build_master_contract_csv(
    exchanges: str | None = Query(None, description="Comma-separated exchange slugs. Default: EXCHANGES from .env "
                                                    "(kalshi,polymarket,polymarket.us,prophetx,limitless-ex)",
                                  examples=["kalshi,polymarket"]),
    sport_ids: str | None = Query(None, description="Comma-separated OddsPapi sportIds. Default: SPORT_IDS from .env "
                                                    "(10 soccer, 11 basketball, 14 NFL, 27 cricket)",
                                  examples=["10"]),
    status: str = Query("all", pattern="^(all|upcoming|live)$",
                        description="all (upcoming + live) | upcoming | live. Finished/cancelled are always skipped"),
    max_fixtures: int | None = Query(None, ge=1, description="Cap fixtures per sport (for a quick test run)"),
    replace_all: bool = Query(False, description="false: replace only the rows of these exchanges+sports and keep "
                                                 "the rest of the file. true: rewrite the whole file"),
    ctx: AppState = Depends(get_ctx),
):
    """Fetches every contract (one outcome of one market of one fixture on one exchange) from OddsPapi
    and saves them to `MasterContract.csv` (path: `MASTER_CONTRACT_PATH` in `.env`).

    One row per OddsPapi odds id (`fixtureId:exchange:outcomeId:playerId`), with fixture info, the
    exchange's own fixture/market/outcome ids, market name/type/period/line, price, implied probability,
    best back/lay with size, the full order book (JSON) and timestamps.

    Cost: 1 `/fixtures` + 1 `/markets` call per sport, then 1 `/fixtures/odds` call per fixture that has
    prices (paced at ~8 req/s). About 1,000 soccer fixtures take ~2-3 minutes. Use `max_fixtures` to test.

    Example: `POST /exchanges/master-contract?exchanges=kalshi,polymarket&sport_ids=10&max_fixtures=20`
    """
    ex = _csv_list(exchanges) or ctx.settings.exchange_list
    valid = {e.value for e in Exchange}
    bad = [e for e in ex if e not in valid]
    if bad:
        raise HTTPException(422, detail=f"Unknown exchange(s): {bad}. Valid: {sorted(valid)}")
    try:
        sports = [int(s) for s in _csv_list(sport_ids)] or ctx.settings.sport_id_list
    except ValueError:
        raise HTTPException(422, detail="sport_ids must be comma-separated integers")
    try:
        return await build_master_contract(ctx.oddspapi, FsPath(ctx.settings.master_contract_path), ex, sports,
                                           status=status, max_fixtures=max_fixtures, replace_all=replace_all)
    except MasterContractBusy as exc:
        raise HTTPException(409, detail=str(exc))
    except PermissionError:
        raise HTTPException(423, detail="MasterContract.csv is locked (open in Excel?). Close it and retry.")
    except ProviderError as exc:
        raise provider_http_error(exc)


@router.get("/master-contract", summary="Download MasterContract.csv",
            description="Returns the last saved `MasterContract.csv`. Build it first with "
                        "`POST /exchanges/master-contract`.\n\nColumns: " +", ".join(f"`{c}`" for c in COLUMNS))
async def download_master_contract(ctx: AppState = Depends(get_ctx)):
    path = FsPath(ctx.settings.master_contract_path)
    if not path.exists():
        raise HTTPException(404, detail="MasterContract.csv not built yet. Call POST /exchanges/master-contract")
    return FileResponse(path, media_type="text/csv", filename="MasterContract.csv")


@router.get("/master-contract/json", summary="MasterContract.csv as JSON (filters + cursor pagination)")
async def master_contract_json(
    exchange: str | None = Query(None, description="Only this exchange, e.g. `kalshi`"),
    sport_id: int | None = Query(None, description="Only this OddsPapi sport id (10 soccer, 11 basketball, 14 NFL)"),
    fixture_id: str | None = Query(None, description="Only this OddsPapi fixture id"),
    ticker: str | None = Query(None, description="Exchange ticker: event (`KXSRBSLGAME-26DEC07RDNIMT`), market "
                                                 "(`KXSRBSLSPREAD-26DEC07RDNIMT`) or contract (`...-RDN`). Not case sensitive"),
    market_type: str | None = Query(None, description="e.g. `1x2`, `spreads`, `totals`, `moneyline`"),
    status: str | None = Query(None, pattern="^(live|upcoming)$", description="`live` or `upcoming`"),
    active: bool | None = Query(None, description="true = only contracts open for trading"),
    search: str | None = Query(None, description="Text in team, tournament or country name, e.g. `Radnicki`"),
    limit: int = Query(1000, ge=1, le=5000, description="Rows per page (max 5000)"),
    cursor: str | None = Query(None, description="`next_cursor` from the previous page. Leave empty for the first page"),
    include_total: bool = Query(False, description="Also count every matching row (`matched_total`); reads the "
                                                   "whole file, so ~1.5 s extra. Ask once, on the first page"),
    ctx: AppState = Depends(get_ctx),
):
    """Every row of the saved `MasterContract.csv` as JSON, one page at a time, with cursor pagination.

    **Getting all the data:** call without `cursor`, then call again with `cursor=<next_cursor>` (same filters)
    until `has_more` is false / `next_cursor` is null. With `limit=5000` the full file (~140k contracts) is
    about 28 pages; each page reads only its own part of the file, so the last page is as fast as the first.

    Each row has the same columns as the CSV; numbers, true/false and the order book (`back_levels`,
    `lay_levels`) are typed, empty cells are `null`.

    Errors: `409` = the file was rebuilt (`POST /exchanges/master-contract`) after your first page; start again
    without `cursor` so all pages come from one build. `400` = the cursor is invalid or the filters changed.

    Reads the file built by `POST /exchanges/master-contract`; it does not call OddsPapi.
    """
    path = FsPath(ctx.settings.master_contract_path)
    if not path.exists():
        raise HTTPException(404, detail="MasterContract.csv not built yet. Call POST /exchanges/master-contract")
    try:
        return await asyncio.to_thread(query_master_contract, path, exchange=exchange, sport_id=sport_id,
                                       fixture_id=fixture_id, ticker=ticker, market_type=market_type, status=status,
                                       active=active, search=search, limit=limit, cursor=cursor,
                                       include_total=include_total)
    except CursorError as exc:
        raise HTTPException(409 if exc.stale else 400, detail=str(exc))
    except (KeyError, csv.Error, UnicodeDecodeError) as exc:
        raise HTTPException(500, detail=f"MasterContract.csv is not in the expected format ({exc}); rebuild it "
                                        f"with POST /exchanges/master-contract")
