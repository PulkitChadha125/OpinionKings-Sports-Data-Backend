"""The full OddsPapi v5 REST catalogue, mirrored one-to-one under /oddspapi.

`GET /oddspapi/<path>?<params>` calls `https://v5.oddspapi.io/en/<path>` with the same parameter names
(see https://docs.oddspapi.io), adds the API key from .env and returns the response untouched.
Vendor errors come back as 502 with the vendor's status and message in `detail`.
"""

from typing import Any

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import RedirectResponse

from app.api import tags
from app.api.deps import get_ctx, provider_http_error
from app.providers.base import ProviderError
from app.state import AppState

router = APIRouter(prefix="/oddspapi")

# --- shared parameters --------------------------------------------------------
IDS = "Comma- or space-separated"
SPORT_ID = Query(None, alias="sportId", description="Single sport id (10 soccer, 11 basketball, 14 American football, 27 cricket)", examples=[10])
TOURNAMENT_ID = Query(None, alias="tournamentId", description="Single tournament id", examples=[17])
BOOKMAKERS = Query(None, alias="bookmakers", description=f"{IDS} bookmaker slugs, e.g. `kalshi,polymarket`", examples=["kalshi"])
FIXTURE_ID = Query(..., alias="fixtureId", description="Single OddsPapi fixture id", examples=["id1000021072083178"])
FUTURE_ID = Query(..., alias="futureId", description="Single future id", examples=["id11000132131631"])
ODDS_IDS = Query(None, alias="oddsIds", description=f"{IDS} odds ids `fixtureId:bookmaker:outcomeId:playerId`",
                 examples=["id1000021072083178:kalshi:101:0"])
SINCE = Query(None, alias="since", description="Only odds with changedAt >= since (epoch milliseconds)")
START_FROM = Query(None, alias="startTimeFrom", description="Start time from (epoch seconds)")
START_TO = Query(None, alias="startTimeTo", description="Start time to (epoch seconds)")


async def _get(ctx: AppState, path: str, params: dict[str, Any] | None = None, timeout: float = 20,
               kind: str | None = None) -> Any:
    try:
        return await ctx.oddspapi.get(path, params, kind=kind, timeout=timeout)
    except ProviderError as exc:
        raise provider_http_error(exc)


# --- reference data -----------------------------------------------------------
@router.get("/sports", tags=[tags.ODDSPAPI_REFERENCE], summary="Sports")
async def sports(sport_ids: str | None = Query(None, alias="sportIds", description=f"{IDS} sport ids"),
                 ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "sports", {"sportIds": sport_ids})


@router.get("/bookmakers", tags=[tags.ODDSPAPI_REFERENCE], summary="Bookmakers / exchanges on our key")
async def bookmakers(bookmakers: str | None = Query(None, description=f"{IDS} slugs; `*` or `all` for every one"),
                     player_props: bool | None = Query(None, alias="playerProps",
                                                       description="true: only bookmakers with player props"),
                     ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "bookmakers", {"bookmakers": bookmakers, "playerProps": player_props})


@router.get("/tournaments", tags=[tags.ODDSPAPI_REFERENCE], summary="Tournaments (by sportId or tournamentIds)")
async def tournaments(sport_id: int | None = SPORT_ID,
                      tournament_ids: str | None = Query(None, alias="tournamentIds", description=f"{IDS} tournament ids"),
                      ctx: AppState = Depends(get_ctx)):
    """Without either filter OddsPapi defaults to sportId=11."""
    return await _get(ctx, "tournaments", {"sportId": sport_id, "tournamentIds": tournament_ids})


@router.get("/seasons", tags=[tags.ODDSPAPI_REFERENCE], summary="Seasons (by seasonIds or tournamentId)")
async def seasons(season_ids: str | None = Query(None, alias="seasonIds", description=f"{IDS} season ids"),
                  tournament_id: int | None = TOURNAMENT_ID, ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "seasons", {"seasonIds": season_ids, "tournamentId": tournament_id})


@router.get("/participants", tags=[tags.ODDSPAPI_REFERENCE], summary="Teams / participants")
async def participants(participant_ids: str | None = Query(None, alias="participantIds", description=f"{IDS} participant ids"),
                       sport_id: int | None = SPORT_ID,
                       player_id: int | None = Query(None, alias="playerId", description="Single player id"),
                       ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "participants", {"participantIds": participant_ids, "sportId": sport_id, "playerId": player_id})


@router.get("/players", tags=[tags.ODDSPAPI_REFERENCE], summary="Players")
async def players(player_ids: str | None = Query(None, alias="playerIds", description=f"{IDS} player ids"),
                  participant_id: int | None = Query(None, alias="participantId", description="Single participant id"),
                  sport_id: int | None = SPORT_ID, ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "players", {"playerIds": player_ids, "participantId": participant_id, "sportId": sport_id})


@router.get("/venues", tags=[tags.ODDSPAPI_REFERENCE], summary="Venues by id")
async def venues(venue_ids: str = Query(..., alias="venueIds", description=f"{IDS} venue ids", examples=["5424"]),
                 ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "venues", {"venueIds": venue_ids})


@router.get("/markets", tags=[tags.ODDSPAPI_REFERENCE], summary="Market and outcome names")
async def markets(market_ids: str | None = Query(None, alias="marketIds", description=f"{IDS} market ids"),
                  sport_id: int | None = SPORT_ID,
                  outcome_ids: str | None = Query(None, alias="outcomeIds", description=f"{IDS} outcome ids"),
                  ctx: AppState = Depends(get_ctx)):
    """Turns `marketId` / `outcomeId` from odds into names (e.g. 101 = Full Time Result, outcome 1)."""
    return await _get(ctx, "markets", {"marketIds": market_ids, "sportId": sport_id, "outcomeIds": outcome_ids})


@router.get("/periods", tags=[tags.ODDSPAPI_REFERENCE], summary="Period keys (p1, p2, ...) and names")
async def periods(ctx: AppState = Depends(get_ctx)):
    """Documented by OddsPapi, but it returned 404 on 2026-12-07 (shows here as 502 with status 404)."""
    return await _get(ctx, "periods")


@router.get("/currencies", tags=[tags.ODDSPAPI_REFERENCE], summary="Currencies and conversion values")
async def currencies(currency: str | None = Query(None, description="Currency code, e.g. EUR, usd, BTC"),
                     ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "currencies", {"currency": currency})


# --- fixtures -----------------------------------------------------------------
@router.get("/fixtures", tags=[tags.ODDSPAPI_FIXTURES], summary="Fixtures (by ids or filters)")
async def fixtures(fixture_ids: str | None = Query(None, alias="fixtureIds", description=f"{IDS} fixture ids"),
                   sport_id: int | None = SPORT_ID, tournament_id: int | None = TOURNAMENT_ID,
                   bookmakers: str | None = BOOKMAKERS,
                   start_time_from: int | None = START_FROM, start_time_to: int | None = START_TO,
                   ctx: AppState = Depends(get_ctx)):
    """With `bookmakers`, each fixture includes `bookmakers.<slug>` (exchange fixture id, URL, hasOdds) and only
    fixtures listed on those bookmakers are returned. Finished matches drop out of this list."""
    return await _get(ctx, "fixtures", {"fixtureIds": fixture_ids, "sportId": sport_id, "tournamentId": tournament_id,
                                        "bookmakers": bookmakers, "startTimeFrom": start_time_from,
                                        "startTimeTo": start_time_to})


@router.get("/fixtures/today", tags=[tags.ODDSPAPI_FIXTURES], summary="Today's fixtures")
async def fixtures_today(sport_id: int | None = SPORT_ID, tournament_id: int | None = TOURNAMENT_ID,
                         bookmakers: str | None = BOOKMAKERS, ctx: AppState = Depends(get_ctx)):
    """Needs `sportId` or `tournamentId` (400 otherwise)."""
    return await _get(ctx, "fixtures/today", {"sportId": sport_id, "tournamentId": tournament_id, "bookmakers": bookmakers})


@router.get("/fixtures/live", tags=[tags.ODDSPAPI_FIXTURES], summary="Live fixtures (score, clock, status)")
async def fixtures_live(sport_id: int | None = SPORT_ID, tournament_id: int | None = TOURNAMENT_ID,
                        bookmakers: str | None = BOOKMAKERS, ctx: AppState = Depends(get_ctx)):
    """Needs `sportId` or `tournamentId` (400 otherwise). Example: `sportId=11&bookmakers=kalshi`."""
    return await _get(ctx, "fixtures/live", {"sportId": sport_id, "tournamentId": tournament_id, "bookmakers": bookmakers})


@router.get("/fixtures/mapping", tags=[tags.ODDSPAPI_FIXTURES], summary="OddsPapi fixture id <-> exchange fixture id")
async def fixtures_mapping(bookmaker: str | None = Query(None, description="Single bookmaker slug", examples=["kalshi"]),
                           fixture_ids: str | None = Query(None, alias="fixtureIds", description=f"{IDS} OddsPapi fixture ids"),
                           bookmaker_fixture_ids: str | None = Query(None, alias="bookmakerFixtureIds",
                                                                     description=f"{IDS} exchange fixture ids, e.g. Kalshi "
                                                                                 "event ticker KXSRBSLGAME-26DEC07RDNIMT"),
                           ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "fixtures/mapping", {"bookmaker": bookmaker, "fixtureIds": fixture_ids,
                                                "bookmakerFixtureIds": bookmaker_fixture_ids})


# --- odds (current) -------------------------------------------------------------
@router.get("/fixtures/odds", tags=[tags.ODDSPAPI_ODDS], summary="Current odds + order book for one fixture")
async def fixture_odds(fixture_id: str = FIXTURE_ID, bookmakers: str | None = BOOKMAKERS, since: int | None = SINCE,
                       market_active: bool | None = Query(None, alias="marketActive", description="Filter on marketActive"),
                       main_line: bool | None = Query(None, alias="mainLine", description="Filter on mainLine"),
                       ctx: AppState = Depends(get_ctx)):
    """`odds.<bookmaker>.<oddsId>` with price, limit, `meta.back[]` / `meta.lay[]` (cents, size), exchange ids.
    Also returns the fixture's score and clock."""
    return await _get(ctx, "fixtures/odds", {"fixtureId": fixture_id, "bookmakers": bookmakers, "since": since,
                                             "marketActive": market_active, "mainLine": main_line})


@router.get("/fixtures/odds/main", tags=[tags.ODDSPAPI_ODDS], summary="Main-line odds for up to 100 fixtures")
async def fixture_odds_main(tournament_id: int | None = TOURNAMENT_ID,
                            fixture_ids: str | None = Query(None, alias="fixtureIds", description=f"{IDS} fixture ids (max 100)"),
                            bookmakers: str | None = BOOKMAKERS, since: int | None = SINCE,
                            ctx: AppState = Depends(get_ctx)):
    """Give exactly one of `tournamentId` or `fixtureIds`."""
    return await _get(ctx, "fixtures/odds/main", {"tournamentId": tournament_id, "fixtureIds": fixture_ids,
                                                  "bookmakers": bookmakers, "since": since}, timeout=60)


@router.get("/fixtures/odds/parlay", tags=[tags.ODDSPAPI_ODDS], summary="Parlay price from odds ids")
async def fixture_odds_parlay(odds_ids: str = Query(..., alias="oddsIds", description=f"{IDS} odds ids, max 20 legs"),
                              ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "fixtures/odds/parlay", {"oddsIds": odds_ids})


@router.get("/fixtures/odds/sgp", tags=[tags.ODDSPAPI_ODDS], summary="Same-game parlay price (one fixture)")
async def fixture_odds_sgp(odds_ids: str = Query(..., alias="oddsIds", description=f"{IDS} odds ids of one fixture, max 20"),
                           ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "fixtures/odds/sgp", {"oddsIds": odds_ids})


# --- history / settlement ---------------------------------------------------------
@router.get("/fixtures/odds/historical", tags=[tags.ODDSPAPI_HISTORY], summary="Every price change for a fixture")
async def fixture_odds_historical(fixture_id: str = FIXTURE_ID,
                                  bookmaker: str | None = Query(None, description="Single bookmaker slug; required when "
                                                                                  "oddsIds is not given", examples=["kalshi"]),
                                  odds_ids: str | None = ODDS_IDS, ctx: AppState = Depends(get_ctx)):
    """`odds.<bookmaker>.<oddsId>.<changedAt>` -> price, limit, active. Large: about 10k rows (2.5 MB) per
    contract for a live match, so pass `oddsIds`. `/contracts/{fixture}/history` returns the same data flattened."""
    return await _get(ctx, "fixtures/odds/historical", {"fixtureId": fixture_id, "bookmaker": bookmaker,
                                                        "oddsIds": odds_ids}, timeout=90)


@router.get("/fixtures/odds/clv", tags=[tags.ODDSPAPI_HISTORY], summary="Opening (olv) and closing (clv) price")
async def fixture_odds_clv(fixture_id: str = FIXTURE_ID, bookmakers: str | None = BOOKMAKERS,
                           odds_ids: str | None = ODDS_IDS, ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "fixtures/odds/clv", {"fixtureId": fixture_id, "bookmakers": bookmakers, "oddsIds": odds_ids})


@router.get("/fixtures/settlement", tags=[tags.ODDSPAPI_HISTORY], summary="Settlement (result) per outcome")
async def fixture_settlement(fixture_id: str = FIXTURE_ID,
                             outcome_id: int | None = Query(None, alias="outcomeId", description="Single outcome id"),
                             player_id: int | None = Query(None, alias="playerId", description="Single player id"),
                             ctx: AppState = Depends(get_ctx)):
    """Returned 502 from OddsPapi on our trial key (2026-12-07)."""
    return await _get(ctx, "fixtures/settlement", {"fixtureId": fixture_id, "outcomeId": outcome_id, "playerId": player_id})


# --- futures -------------------------------------------------------------------
@router.get("/futures", tags=[tags.ODDSPAPI_FUTURES], summary="Futures (by ids, sport or tournament)")
async def futures(future_ids: str | None = Query(None, alias="futureIds", description="Comma-separated future ids"),
                  sport_id: int | None = SPORT_ID, tournament_id: int | None = TOURNAMENT_ID,
                  start_time_from: int | None = START_FROM, start_time_to: int | None = START_TO,
                  bookmakers: str | None = Query(None, description="Note: OddsPapi says no future carries a bookmaker "
                                                                   "mapping yet, so any value returns an empty list"),
                  ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "futures", {"futureIds": future_ids, "sportId": sport_id, "tournamentId": tournament_id,
                                       "startTimeFrom": start_time_from, "startTimeTo": start_time_to,
                                       "bookmakers": bookmakers})


@router.get("/futures/live", tags=[tags.ODDSPAPI_FUTURES], summary="Live futures")
async def futures_live(sport_id: int | None = SPORT_ID, tournament_id: int | None = TOURNAMENT_ID,
                       bookmakers: str | None = BOOKMAKERS, ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "futures/live", {"sportId": sport_id, "tournamentId": tournament_id, "bookmakers": bookmakers})


@router.get("/futures/odds", tags=[tags.ODDSPAPI_FUTURES], summary="Current odds for one future")
async def future_odds(future_id: str = FUTURE_ID, bookmakers: str | None = BOOKMAKERS, since: int | None = SINCE,
                      main_lines: bool | None = Query(None, alias="mainLines", description="Only main lines"),
                      include_future: bool | None = Query(None, alias="includeFuture", description="Include futureMeta"),
                      ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "futures/odds", {"futureId": future_id, "bookmakers": bookmakers, "since": since,
                                            "mainLines": main_lines, "includeFuture": include_future})


@router.get("/futures/odds/clv", tags=[tags.ODDSPAPI_FUTURES], summary="Opening / closing price for a future")
async def future_odds_clv(future_id: str = FUTURE_ID, bookmakers: str | None = BOOKMAKERS,
                          odds_ids: str | None = ODDS_IDS, ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "futures/odds/clv", {"futureId": future_id, "bookmakers": bookmakers, "oddsIds": odds_ids})


@router.get("/futures/odds/historical", tags=[tags.ODDSPAPI_FUTURES], summary="Every price change for a future")
async def future_odds_historical(future_id: str = FUTURE_ID,
                                 bookmakers: str | None = Query(None, description="Exactly one slug when oddsIds is not given"),
                                 odds_ids: str | None = ODDS_IDS, ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "futures/odds/historical", {"futureId": future_id, "bookmakers": bookmakers,
                                                       "oddsIds": odds_ids}, timeout=90)


@router.get("/futures/mapping", tags=[tags.ODDSPAPI_FUTURES], summary="Future id <-> exchange future id")
async def futures_mapping(bookmaker: str = Query(..., description="Single bookmaker slug", examples=["kalshi"]),
                          future_ids: str | None = Query(None, alias="futureIds", description=f"{IDS} future ids"),
                          bookmaker_future_ids: str | None = Query(None, alias="bookmakerFutureIds",
                                                                   description=f"{IDS} exchange future ids"),
                          ctx: AppState = Depends(get_ctx)):
    return await _get(ctx, "futures/mapping", {"bookmaker": bookmaker, "futureIds": future_ids,
                                               "bookmakerFutureIds": bookmaker_future_ids})


@router.get("/futures/settlement", tags=[tags.ODDSPAPI_FUTURES], summary="Settlement for a future")
async def future_settlement(future_id: str = FUTURE_ID, ctx: AppState = Depends(get_ctx)):
    """OddsPapi: rolling out, not yet serving results."""
    return await _get(ctx, "futures/settlement", {"futureId": future_id})


# --- media ---------------------------------------------------------------------
async def _media(ctx: AppState, path: str):
    data = await _get(ctx, path, kind="rest:media")  # one latency key, not one per image
    if isinstance(data, dict) and data.get("redirect"):
        return RedirectResponse(data["redirect"])
    return data


@router.get("/media/bookmakers/{slug}", tags=[tags.ODDSPAPI_MEDIA], summary="Bookmaker logo (redirect)")
async def media_bookmaker(slug: str = Path(..., examples=["pinnacle"]), ctx: AppState = Depends(get_ctx)):
    return await _media(ctx, f"media/bookmakers/{slug}")


@router.get("/media/categories/{category}", tags=[tags.ODDSPAPI_MEDIA], summary="Country / category icon (redirect)")
async def media_category(category: str = Path(..., examples=["de"]), ctx: AppState = Depends(get_ctx)):
    return await _media(ctx, f"media/categories/{category}")


@router.get("/media/tournaments/{tournament_id}", tags=[tags.ODDSPAPI_MEDIA], summary="Tournament image (redirect)")
async def media_tournament(tournament_id: str = Path(..., examples=["210"]), ctx: AppState = Depends(get_ctx)):
    return await _media(ctx, f"media/tournaments/{tournament_id}")


@router.get("/media/participants/{participant_id}", tags=[tags.ODDSPAPI_MEDIA], summary="Team / participant image (redirect)")
async def media_participant(participant_id: str = Path(..., examples=["25737"]), ctx: AppState = Depends(get_ctx)):
    return await _media(ctx, f"media/participants/{participant_id}")
