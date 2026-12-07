"""Swagger section names. Swagger UI shows tags in the order of OPENAPI_TAGS:
OddsPapi sections first, then SportsDataIO, then our own backend endpoints."""

ODDSPAPI_EXCHANGES = "OddsPapi - Exchanges, fixtures & odds"
ODDSPAPI_CONTRACTS = "OddsPapi - Contracts: one match on one exchange (check against Kalshi)"
ODDSPAPI_REFERENCE = "OddsPapi API - Reference data"
ODDSPAPI_FIXTURES = "OddsPapi API - Fixtures (upcoming, today, live, mapping)"
ODDSPAPI_ODDS = "OddsPapi API - Odds (current prices)"
ODDSPAPI_HISTORY = "OddsPapi API - Historical odds, CLV & settlement"
ODDSPAPI_FUTURES = "OddsPapi API - Futures (outrights)"
ODDSPAPI_MEDIA = "OddsPapi API - Media (images)"
ODDSPAPI_RAW = "OddsPapi - Raw passthrough (trial only)"
SDIO_STATS = "SportsDataIO - Scores, stats, lineups & injuries"
SDIO_RAW = "SportsDataIO - Raw passthrough (trial only)"
BACKEND_FIXTURES = "Backend - Fixtures & market lifecycle"
BACKEND_LIVE = "Backend - Live WebSocket"
BACKEND_ADMIN = "Backend - Admin jobs"
BACKEND_HEALTH = "Backend - Health & vendor metrics"

_CATALOG_NOTE = (" Mirrors the OddsPapi endpoint of the same path one-to-one (`/oddspapi/X` = `https://v5.oddspapi.io/en/X`): "
                 "same parameter names as https://docs.oddspapi.io, response untouched, API key added by the server.")

OPENAPI_TAGS = [
    {"name": ODDSPAPI_EXCHANGES, "description":
        "**Vendor 1: OddsPapi** (`https://v5.oddspapi.io`, key `ODDSPAPI_API_KEY`). Prediction-market data: "
        "matches listed on Kalshi, Polymarket, Polymarket US, ProphetX, Limitless..., live prices with order-book "
        "depth, and each exchange's own id for a match (Kalshi ticker, Polymarket slug). Sport ids: 10 soccer, "
        "11 basketball, 14 American football, 27 cricket."},
    {"name": ODDSPAPI_CONTRACTS, "description":
        "One match, or some of its contracts, on one exchange, shaped for checking against the exchange's own site. "
        "`{fixture}` accepts an OddsPapi fixture id (`id1000021072083178`) **or** the exchange's event ticker "
        "(Kalshi `KXSRBSLGAME-26DEC07RDNIMT`). Filter with `ticker` (Kalshi market ticker such as "
        "`KXSRBSLGAME-26DEC07RDNIMT-RDN`) or `odds_ids`. Each contract has `yes_bid` / `yes_ask` (compare with "
        "Kalshi's Yes price), the order book, live score and clock. For a live feed of the same contract use the "
        "WebSocket `ws://localhost:8000/ws/contract` (see the Backend - Live WebSocket section)."},
    {"name": ODDSPAPI_REFERENCE, "description": "Sports, bookmakers, tournaments, seasons, teams, players, venues, "
                                                "markets, periods, currencies." + _CATALOG_NOTE},
    {"name": ODDSPAPI_FIXTURES, "description": "Fixture lists and exchange id mapping." + _CATALOG_NOTE},
    {"name": ODDSPAPI_ODDS, "description": "Current prices: one fixture, main lines for many fixtures, parlays." + _CATALOG_NOTE},
    {"name": ODDSPAPI_HISTORY, "description":
        "Every price change of a contract (`/fixtures/odds/historical`), opening and closing price "
        "(`/fixtures/odds/clv`), settlement. History rows carry price, limit and active only (no order-book depth). "
        "`/fixtures/settlement` returned 502 from OddsPapi on our trial (2026-12-07)." + _CATALOG_NOTE},
    {"name": ODDSPAPI_FUTURES, "description": "Outright / season markets." + _CATALOG_NOTE},
    {"name": ODDSPAPI_MEDIA, "description": "Logos and images. Returns a redirect to the image." + _CATALOG_NOTE},
    {"name": ODDSPAPI_RAW, "description":
        "Any OddsPapi GET endpoint, with the key added on the server side. Example: path `fixtures/today`, "
        "query `sportId=10`. Docs: https://docs.oddspapi.io. Remove in production."},
    {"name": SDIO_STATS, "description":
        "**Vendor 2: SportsDataIO** (`https://api.sportsdata.io`, key `SPORTSDATAIO_API_KEY`). Game data: schedules, "
        "live and final scores, box scores (player and team stats), lineups, injuries. The free trial covers soccer for "
        "UEFA Champions League (competition 3) only, plus NBA/MLB/NHL. Returns 503 until the key is set."},
    {"name": SDIO_RAW, "description":
        "Any SportsDataIO GET endpoint, with the key added on the server side. Example path: "
        "`v4/soccer/scores/json/Competitions`. Remove in production."},
    {"name": BACKEND_FIXTURES, "description":
        "Our own database: fixtures merged from both vendors, with lifecycle state "
        "(SCHEDULED, ACTIVE, LIVE, FINISHED, ...) and the exchange markets mapped to each one."},
    {"name": BACKEND_LIVE, "description":
        "Swagger can't open WebSockets; use `python -m scripts.contract_watch` or any WebSocket client.\n\n"
        "**`ws://localhost:8000/ws/contract`**: live feed for one match or contract, no background jobs needed. "
        "Query: `fixture` (OddsPapi id or exchange event ticker), `exchange` (default `kalshi`), `ticker` and/or "
        "`odds_ids` (only these contracts), `history=true` (send every past price change first; needs `ticker` or "
        "`odds_ids`), `history_limit` (last N changes per contract). Messages: `subscribed`, `snapshot`, `history`, "
        "`history_complete`, then live `odds` / `scores` / `clocks` / `fixtures` / `bookmakers`, and `heartbeat` "
        "every 25 s.\n\n"
        "**`ws://localhost:8000/ws/live`**: everything from the background stream "
        "(needs `BACKGROUND_JOBS_ENABLED=true`). `GET /ws/contract/status` lists open contract streams."},
    {"name": BACKEND_ADMIN, "description": "Trigger the background jobs by hand."},
    {"name": BACKEND_HEALTH, "description": "Service status, key configuration and per-vendor latency metrics."},
]
