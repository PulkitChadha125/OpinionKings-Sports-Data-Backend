"""One match / one contract on one exchange: live snapshot, score and full price history.

Built for checking our data against the exchange's own site (e.g. kalshi.com). The live feed of the
same contract is the WebSocket `/ws/contract` (app/api/live.py).
"""

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from app.api import tags
from app.api.deps import get_ctx, provider_http_error
from app.api.exchanges import Exchange
from app.providers.base import ProviderError
from app.services import contracts as svc
from app.services.normalize import as_list
from app.state import AppState

router = APIRouter(prefix="/contracts", tags=[tags.ODDSPAPI_CONTRACTS])

FIXTURE = Path(..., description="OddsPapi fixture id (`id1000021072083178`) or the exchange's event ticker "
                                "(Kalshi `KXSRBSLGAME-26DEC07RDNIMT`; a market ticker works too)",
               examples=["KXSRBSLGAME-26DEC07RDNIMT"])
EXCHANGE = Query(Exchange.kalshi, description="Exchange (OddsPapi bookmaker slug)")
TICKER = Query(None, description="Only these contracts: comma-separated exchange tickers. Kalshi market ticker "
                                 "`KXSRBSLGAME-26DEC07RDNIMT-RDN` = one contract; event ticker = all its outcomes",
               examples=["KXSRBSLGAME-26DEC07RDNIMT-RDN"])
ODDS_IDS = Query(None, description="Only these contracts: comma-separated OddsPapi odds ids "
                                   "`fixtureId:exchange:outcomeId:playerId` (the `odds_id` column of MasterContract.csv)",
                 examples=["id1000021072083178:kalshi:101:0"])


async def _fixture_id(ctx: AppState, exchange: str, fixture: str) -> str:
    try:
        return await svc.resolve_fixture_id(ctx.oddspapi, exchange, fixture)
    except svc.ContractNotFound as exc:
        raise HTTPException(404, detail=str(exc))


def _odds_ids(raw: str | None, fixture_id: str, exchange: str) -> list[str]:
    ids = svc.csv_list(raw)
    try:
        svc.validate_odds_ids(ids, fixture_id, exchange)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc))
    return ids


@router.get("/lookup", summary="Exchange ticker -> OddsPapi fixture id")
async def lookup(ticker: str = Query(..., description="Exchange event/market ticker, e.g. KXSRBSLGAME-26DEC07RDNIMT"),
                 exchange: Exchange = EXCHANGE, ctx: AppState = Depends(get_ctx)):
    """Finds the OddsPapi match for an exchange ticker (uses OddsPapi `/fixtures/mapping?bookmakerFixtureIds=`)."""
    try:
        fid = await _fixture_id(ctx, exchange.value, ticker)
        fixtures = as_list(await ctx.oddspapi.fixtures_by_ids([fid], bookmakers=[exchange.value]))
    except ProviderError as exc:
        raise provider_http_error(exc)
    summary = svc.fixture_summary(fixtures[0], exchange.value) if fixtures else None
    return {"ticker": ticker, "exchange": exchange.value, "fixture_id": fid, "fixture": summary}


@router.get("/{fixture}", summary="Live snapshot: score, clock and every contract with Yes bid/ask")
async def contract_snapshot(fixture: str = FIXTURE, exchange: Exchange = EXCHANGE,
                            ticker: str | None = TICKER, odds_ids: str | None = ODDS_IDS,
                            active_only: bool = Query(False, description="Skip suspended / inactive contracts"),
                            ctx: AppState = Depends(get_ctx)):
    """Current state of a match on one exchange, fetched live from OddsPapi.

    - `fixture`: match info, **live score** (`score`, `period_scores`), **clock**, status, the exchange's
      event ticker and URL.
    - `contracts[]`: one per outcome. Compare with the exchange's site:
      - `ticker` = Kalshi market ticker, `side` = yes/no
      - `yes_ask` = price to buy Yes (Kalshi "Yes" button), `yes_bid` = 1 - price to buy No
      - `back_size` / `lay_size` = size at the best price, `back_levels` / `lay_levels` = order book
      - `price` = decimal odds (1 / yes_ask), `changed_at_utc` = last change seen by OddsPapi

    Examples: `/contracts/KXSRBSLGAME-26DEC07RDNIMT?exchange=kalshi`,
    `/contracts/KXSRBSLGAME-26DEC07RDNIMT?ticker=KXSRBSLGAME-26DEC07RDNIMT-RDN`
    """
    try:
        fid = await _fixture_id(ctx, exchange.value, fixture)
        return await svc.snapshot(ctx.oddspapi, fid, exchange.value, _odds_ids(odds_ids, fid, exchange.value),
                                  svc.csv_list(ticker), active_only)
    except svc.ContractNotFound as exc:
        raise HTTPException(404, detail=str(exc))
    except ProviderError as exc:
        raise provider_http_error(exc)


@router.get("/{fixture}/score", summary="Live score, clock and status only (no prices)")
async def contract_score(fixture: str = FIXTURE, exchange: Exchange = EXCHANGE, ctx: AppState = Depends(get_ctx)):
    """Cheap: uses OddsPapi `/fixtures` (200 req/min), not the odds endpoint. Finished matches may return 404
    because OddsPapi drops them from `/fixtures`."""
    try:
        fid = await _fixture_id(ctx, exchange.value, fixture)
        rows = as_list(await ctx.oddspapi.fixtures_by_ids([fid], bookmakers=[exchange.value]))
    except ProviderError as exc:
        raise provider_http_error(exc)
    if not rows:
        raise HTTPException(404, detail=f"OddsPapi returned no fixture for {fid}")
    return svc.fixture_summary(rows[0], exchange.value)


@router.get("/{fixture}/history", summary="Full price history + opening/closing price for selected contracts")
async def contract_history(fixture: str = FIXTURE, exchange: Exchange = EXCHANGE,
                           ticker: str | None = TICKER, odds_ids: str | None = ODDS_IDS,
                           since: int | None = Query(None, description="Only changes at/after this time (epoch ms)"),
                           limit: int | None = Query(None, ge=1, description="Only the last N changes per contract"),
                           ctx: AppState = Depends(get_ctx)):
    """Every price change OddsPapi recorded for the selected contracts (oldest first), plus the current state,
    the `opening` price (first price OddsPapi saw) and the `closing` price (the closing line, i.e. the price at
    kick-off; for a match that hasn't started it is the latest pre-match price).

    Needs `ticker` or `odds_ids` (at most 50 contracts). A busy live contract has about 10,000 changes;
    use `limit` or `since` to shorten. History rows have price, implied probability, limit and active only:
    OddsPapi does not keep order-book depth in history, so there is no bid.

    Example: `/contracts/KXSRBSLGAME-26DEC07RDNIMT/history?ticker=KXSRBSLGAME-26DEC07RDNIMT-RDN&limit=500`
    """
    tickers = svc.csv_list(ticker)
    try:
        fid = await _fixture_id(ctx, exchange.value, fixture)
        ids = _odds_ids(odds_ids, fid, exchange.value)
        if not ids and not tickers:
            raise HTTPException(422, detail="Give `ticker` or `odds_ids`: history of a whole match is too large")
        return await svc.history(ctx.oddspapi, fid, exchange.value, ids, tickers, since, limit)
    except svc.ContractNotFound as exc:
        raise HTTPException(404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc))
    except ProviderError as exc:
        raise provider_http_error(exc)
