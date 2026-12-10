# OpinionKings – Sports Data Backend

FastAPI backend that pulls **prediction-market data** and **sports data** from two vendors,
normalizes it, automatically activates markets 24 h before kick-off, and streams live updates
to the OpinionKings frontend.

| # | Vendor | What we use it for | Status |
|---|---|---|---|
| 1 | **OddsPapi** (v5 / B2B trial) | Fixtures, live status, scores, odds with order-book depth, and each exchange's own id for a match on Kalshi, Polymarket, Polymarket US, ProphetX, Limitless … (REST + WebSocket) | ✅ Key configured, verified with live data |
| 2 | **SportsDataIO** | Live scores, box scores (player/team stats), lineups, injuries, historical data | ⏳ No key yet (endpoints return 503) |

> November proof of concept and vendor-evaluation build. It also measures each vendor's latency and reliability for the vendor recommendation.
> **Progress log, known issues and next steps: [`CLAUDE.md`](CLAUDE.md).**

---

## 1. Quick start (Windows)

1. Double-click **`run project.bat`**. It creates `.venv`, installs `requirements.txt`, creates `.env` from
   `.env.example` the first time, and starts the server at **http://localhost:8000**.
2. Keys go in `.env` (gitignored, never commit it):
   ```env
   ODDSPAPI_API_KEY=...        # already set
   SPORTSDATAIO_API_KEY=...    # still needed
   ```
3. Restart `run project.bat` after **any** `.env` change. `--reload` only watches `.py` files.

| URL | What |
|---|---|
| http://localhost:8000/docs | **Swagger UI** (dark theme, search box, request timings): OddsPapi sections first, then SportsDataIO, then Backend |
| http://localhost:8000/redoc | ReDoc (read-only docs) |
| http://localhost:8000/openapi.json | OpenAPI spec (also saved to `docs/openapi.json`) |
| http://localhost:8000/health | Status, key configuration, WebSocket connection |

**Background jobs on/off:** `BACKGROUND_JOBS_ENABLED=false` in `.env` turns off the fixture sync, market activation
**and** the OddsPapi WebSocket, so the API only answers what you call. It is currently `false`.

Manual setup instead of the .bat:
```bash
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload
```

### Run with Docker (local or server)
`Dockerfile` + `docker-compose.yml` run the app as container **`ok-sports-backend`** on **http://127.0.0.1:8002**
(Python 3.12, one worker, no `--reload`, healthcheck on `/health`, `restart: unless-stopped`).
```bash
docker compose up -d --build   # build + start
docker compose ps              # status (should say "healthy")
docker compose logs -f         # logs
docker compose down            # stop
```
- `.env` is read at runtime (`env_file`) and is never copied into the image.
- `./data` holds `sportdata.db` and `MasterContract.csv`, so they survive rebuilds.
- The port is bound to `127.0.0.1` only. Put a reverse proxy (Nginx, with WebSocket upgrade headers) in front to publish it.
- **Linux:** the container must run as the user that owns `./data`. Add `APP_UID=<id -u>` and `APP_GID=<id -g>` to `.env`,
  or it exits with "unable to open database file". Default is 1000.

## 2. Testing

```bash
.venv\Scripts\python -m pytest -q                       # 44 unit/integration tests (vendors mocked)
.venv\Scripts\python -m scripts.test_apis               # hits every REAL vendor endpoint + 30 s WebSocket
.venv\Scripts\python -m scripts.test_apis --skip-ws     # REST only
.venv\Scripts\python -m scripts.export_endpoints_csv    # docs/api_endpoints.csv: every endpoint, params, real response
.venv\Scripts\python -m scripts.export_openapi          # docs/openapi.json
```
`test apis.bat` runs the unit tests and the live vendor test. The live test saves raw responses to `samples/` and a
report to `reports/` (both gitignored).

**WebSocket continuity (is the price feed continuous?)**

```bat
:: 1. Vendor side: OddsPapi -> our consumer. Prints msg/s, longest silence, delay and disconnects; ends PASS/FAIL
.venv\Scripts\python -m scripts.ws_monitor --seconds 600 --every 30
.venv\Scripts\python -m scripts.ws_monitor --channels odds --bookmakers kalshi --sport-ids 10   :: narrower
.venv\Scripts\python -m scripts.ws_monitor --active-fixtures 50                              :: only 50 matches

:: 2. Frontend side: start the server with the stream on, then connect to /ws/live like the frontend
set "BACKGROUND_JOBS_ENABLED=true"
.venv\Scripts\python -m uvicorn app.main:app --port 8000
.venv\Scripts\python -m scripts.live_client --seconds 180 --every 15
.venv\Scripts\python -m scripts.live_client --fixture-id id1000077268380666                   :: one match
```

PASS means no disconnects and no silence longer than 15 s (`--max-gap`). In the delay column, a constant
offset is clock skew between this PC and OddsPapi. A delay that keeps rising means we are falling behind.
`GET /health` shows the live connection status and message counts. `GET /metrics/latency` shows the
`ws:odds` delay.

**Endpoint reference:** [`docs/api_endpoints.csv`](docs/api_endpoints.csv) lists every endpoint with its parameters,
a ready-to-paste `curl` command and a real example response. Opens in Excel.

---

## 3. Vendor 1: OddsPapi (prediction-market exchanges)

| | |
|---|---|
| Base URL | `https://v5.oddspapi.io/{lang}`, header `X-API-Key` |
| WebSocket | `wss://v5.oddspapi.io/ws` |
| Docs | https://docs.oddspapi.io · full bundle: https://docs.oddspapi.io/llms-full.txt · status: https://oddspapi-v5.instatus.com/ |
| Trial | 14 days from 2026-11-17, pre-game + in-play |
| Bookmakers on trial | `kalshi`, `polymarket`, `polymarket.us`, `prophetx`, `limitless-ex`, `draftkings-predictions`, `betfair-ex`, `matchbook`, `4casters`, `overtime.io` |
| Tracked now (`EXCHANGES`) | `kalshi, polymarket, polymarket.us, prophetx, limitless-ex` |
| Sport ids | 10 soccer · 11 basketball · 14 American football · **27 cricket** |
| Rate limits | 10 req/s on odds endpoints, 200 req/min elsewhere |
| Code | `app/providers/oddspapi.py`, `app/services/oddspapi_ws.py`, `app/api/exchanges.py` |

### Endpoints (Swagger → *OddsPapi - …*)

| Step | Request | Returns |
|---|---|---|
| 1 | `GET /exchanges/sports` | All sports and their ids |
| 2 | `GET /exchanges` | Exchange metadata (name, `staleOdds` flag …) |
| 3 | `GET /exchanges/{exchange}/fixtures?sport_id=10&status=upcoming` | Matches listed on that exchange (`status`: all / upcoming / live; `raw=true` for the vendor payload, which includes `bookmakers.<exchange>.bookmakerFixtureId`) |
| 4 | `GET /exchanges/{exchange}/fixtures/{fixture_id}/odds` | Prices for every market of the match, with back/lay order-book depth |
| 5 | `GET /exchanges/{exchange}/mapping?fixture_ids=id1,id2` | The exchange's own id for the match (e.g. Kalshi `KXINTLFRIENDLYGAME-26NOV17KSAUZB`) |
| – | `GET /vendors/oddspapi/{path}?…` | Any OddsPapi GET, untouched (trial only) |

```bash
curl "http://localhost:8000/exchanges/kalshi/fixtures?sport_id=10&status=upcoming"
curl "http://localhost:8000/exchanges/polymarket/fixtures?sport_id=11&status=live"
curl "http://localhost:8000/exchanges/kalshi/fixtures?sport_id=27&status=upcoming"        # cricket
curl "http://localhost:8000/exchanges/kalshi/fixtures/FIXTURE_ID/odds"
curl "http://localhost:8000/exchanges/kalshi/mapping?fixture_ids=FIXTURE_ID"
curl "http://localhost:8000/vendors/oddspapi/fixtures/today?sportId=10"                    # sportId is required
```

### Vendor errors (expired subscription, no access, ...)

When OddsPapi (or SportsDataIO) answers with an error, our REST API returns **the same HTTP status and the same JSON
body**, plus the header `X-Error-Source: oddspapi` (or `sportsdataio`). This covers `/exchanges/*`, `/contracts/*`,
`/oddspapi/*`, `/vendors/*`, `/stats/*` and `/admin/*` (`app/api/errors.py`). Examples (real OddsPapi bodies, 2026-12-10):

| Case | Status | Body |
|---|---|---|
| Subscription expired / wrong key | 401 | `{"error":401,"message":"invalid apiKey","code":"invalid_api_key"}` |
| Plan does not include it | 403 | `{"code":"channel_not_allowed", ...}` |
| Bad parameters | 422 | `{"error":422,"message":"Validation error","code":"validation_error","details":[...]}` |
| OddsPapi does not answer (timeout, network) | 504 | `{"error":504,"message":"oddspapi did not respond: ...","code":"upstream_unreachable"}` |
| OddsPapi answers with HTML / non-JSON | its status | `{"error":<status>,"message":"<text>","code":"upstream_error"}` |

Frontend rule: no `X-Error-Source` header = our own error (`{"detail": ...}`, e.g. 404 fixture not found, or 503 when a
vendor key is not set in `.env`); with the header = the vendor's error, shown as-is. WebSocket `{"type":"error"}`
messages caused by a vendor error carry the same data in `source`, `status` and `upstream`. `/fixtures/*` reads our
own database and never calls OddsPapi, so it keeps returning the last synced data after the subscription ends.

### One match / one contract: check it against Kalshi (`/contracts`, `/ws/contract`)

Everything goes through our backend; the OddsPapi key stays on the server. `{fixture}` accepts either an
OddsPapi fixture id (`id1000021072083178`) or the exchange's event ticker (Kalshi `KXSRBSLGAME-26DEC07RDNIMT`).
`ticker` narrows to one market (`KXSRBSLGAME-26DEC07RDNIMT-RDN`); `odds_ids` takes OddsPapi odds ids
(`odds_id` column of MasterContract.csv). `exchange` defaults to `kalshi`.

| Request | Returns |
|---|---|
| `GET /contracts/lookup?ticker=KXSRBSLGAME-26DEC07RDNIMT` | The OddsPapi fixture id for a Kalshi ticker, plus match info |
| `GET /contracts/{fixture}` | **Live snapshot**: score, period scores, clock, status, Kalshi event ticker and URL, and every contract with `ticker`, `yes_bid`, `yes_ask`, sizes, order book |
| `GET /contracts/{fixture}/score` | Score, clock and status only (cheaper, no prices) |
| `GET /contracts/{fixture}/history?ticker=...&limit=500` | **History**: every price change (oldest first), plus `opening` and `closing` (price at kick-off) |
| `WS /ws/contract?fixture=...&ticker=...&history=true` | **Live feed**: snapshot, optional full history, then live odds / score / clock / status |
| `GET /ws/contract/status` | Which matches are being streamed and the upstream connection state |

How the fields compare with Kalshi (checked against Kalshi's own API on 2026-12-07; exact or 1¢ apart, the gap
being the time between the two requests):

| Our field | Kalshi |
|---|---|
| `fixture.exchange_fixture_id` | event ticker |
| `contracts[].ticker` | market ticker (the `bookmaker_outcome_id` without `:yes`) |
| `contracts[].yes_ask` (= best back `cents`) | Yes ask = price to buy Yes |
| `contracts[].yes_bid` (= 1 − best lay `cents`) | Yes bid |
| `contracts[].back_size` | size at the Yes ask |
| `fixture.score`, `fixture.clock` | the live score on the Kalshi page |

**Worked example (verified 2026-12-07, Radnicki Nis vs IMT Novi Beograd, Serbian Superliga).**
Call: `curl "http://localhost:8000/contracts/KXSRBSLGAME-26DEC07RDNIMT"`, fetched at 13:56:25 UTC, 95', score 3–2.
The Kalshi page at the same time showed RDN **99%**, TIE **1%**, IMT **1%**, score **3 - 2**, `2ND - 90+5'`.

| Kalshi page | Where it is in the JSON |
|---|---|
| Score `3 - 2` | `fixture.score` → `{"home": 3, "away": 2}` |
| `2ND - 90+5'` | `fixture.clock.currentPeriod` = `p2`, `fixture.clock.currentTime` = `95:26` |
| RDN **99** | item with `"ticker": "KXSRBSLGAME-26DEC07RDNIMT-RDN"` → `"yes_ask": 0.99` (also `"back_cents": 0.99`) = YES 99¢ |
| RDN NO button **2¢** | same item → `"lay_cents": 0.02` (= 1 − `yes_bid` 0.98) |
| TIE **1** | item with `"ticker": "KXSRBSLGAME-26DEC07RDNIMT-TIE"` → `"yes_bid": 0.01`; `"yes_ask": 0.02` = TIE YES button 2¢ |
| IMT **1** | not in this response: OddsPapi sent no IMT contract in the live odds at that time. Its prices are in the history: `GET /contracts/id1000021072083178/history?odds_ids=id1000021072083178:kalshi:103:0` (101 = RDN, 102 = TIE, 103 = IMT); the last changes were 1¢ |

Rules of thumb:
- Find the contract by its `ticker` (`-RDN`, `-TIE`, `-IMT`) and use the `"side": "yes"` row. On `"side": "no"`
  rows (spread/total markets) `yes_bid`/`yes_ask` are the No prices.
- Kalshi YES button = `yes_ask` × 100. Kalshi NO button = 100 − `yes_bid` × 100 (= `lay_cents` × 100).
- Kalshi's big **%** ("chance") comes from the last trade. OddsPapi has no trade data, so it is not a field here;
  `yes_ask` or the midpoint `(yes_bid + yes_ask) / 2` is the nearest value. It matches closely on busy markets and
  can differ on thin ones (TIE showed 7% on Kalshi while our price was 3–4¢ at 13:58).
- Skip `price` (decimal odds, = 1 / `yes_ask`), `implied_probability` (= `yes_ask`), `back_levels`/`lay_levels`
  (order book) and `external_ids` when comparing.
- After the final whistle the response has `status_name: "Finished"` and no contracts (Kalshi closed trading);
  `history?ticker=` then fails, use `history?odds_ids=` instead.

History rows only have price, implied probability (= 1 / price ≈ Yes ask), limit and active. OddsPapi keeps no
order-book depth in history, so there is no historical bid. A busy live contract has 10,000+ changes.

**Live feed in a terminal.** The server must be running; background jobs are **not** needed:
```bat
.venv\Scripts\python -m scripts.contract_watch --fixture KXSRBSLGAME-26DEC07RDNIMT
.venv\Scripts\python -m scripts.contract_watch --ticker KXSRBSLGAME-26DEC07RDNIMT-RDN --history --history-limit 50
.venv\Scripts\python -m scripts.contract_watch --fixture KXCBAGAME-26DEC070635BEDSHAX --clock --save reports\watch.jsonl
```
It prints the snapshot, then a line each time a contract's Yes bid or ask changes (`--all` for every update,
including size-only changes), score changes, and a heartbeat after 25 s of silence. `--save` also writes every
message to a JSON-lines file.

`/ws/contract` messages: `subscribed` → `snapshot` → (`history` chunks of 1,000 rows → `history_complete`) → live
`odds` (`contracts[]` with the fields above and `delay_ms`), `scores`, `clocks`, `fixtures` (status),
`bookmakers` (exchange suspended / stale), `heartbeat` every 25 s, `error`. Each watched match opens one OddsPapi
WebSocket filtered to that fixture and exchange. Clients watching the same match share it, and it closes when the
last one leaves. OddsPapi allows 8 connections per key, so at most `CONTRACT_WS_MAX_UPSTREAMS` (default 5)
matches can be watched at once.

### Live feed for any tickers: `WS /ws/stream` (subscribe by message)

Connect **once**, then subscribe and unsubscribe to Kalshi tickers by sending JSON messages. Tickers can come from
different matches and sports on the same connection. No background jobs needed; the OddsPapi key stays on the server.

```
ws://localhost:8000/ws/stream?exchange=kalshi            (optional: &tickers=A,B to subscribe on connect)
```

| You send | You get back |
|---|---|
| `{"action": "subscribe", "tickers": ["KXSRBSLGAME-26DEC07RDNIMT-RDN", "KXCBAGAME-26DEC070635BEDSHAX"]}` | per match: `subscribed` (fixtureId, event ticker, your tickers on it), then `snapshot` (same as `GET /contracts/{fixture}`), then live updates |
| `{"action": "subscribe", "tickers": ["..."], "history": true, "history_limit": 100}` | the same, plus `history` chunks (1,000 rows each) and `history_complete` before live |
| `{"action": "unsubscribe", "tickers": ["..."]}` | `unsubscribed` (`tickers`, `not_subscribed`, `remaining`) |
| `{"action": "list"}` | `subscriptions`: every match and ticker you follow |
| `{"action": "ping"}` | `pong` |

- **No subscription = everything:** right after connecting (and after unsubscribing from everything) you receive
  **every** Kalshi match the feed carries (tested 2026-12-07: ~450 matches, ~380 messages/s). The first
  `subscribe` switches you to your tickers only. Connect with `&all=false` to receive nothing until you subscribe.
  `welcome`, `heartbeat`, `unsubscribed` and `subscriptions` show the current `mode` (`all`, `subscribed`, `idle`).
  In all-data mode `event_ticker` is `null` and `market_name` can be `null` for markets of sports not loaded yet.
- **Ticker types:** a market ticker (`...-RDN`) is one contract; an event ticker (`KX...GAME-...`) is every contract
  of that match. Tickers are not case sensitive. Up to 500 tickers per connection.
- **Live messages** (only for your tickers): `odds`, `scores`, `clocks`, `fixtures` (status), `bookmakers`
  (exchange suspended / stale), plus `heartbeat` every 25 s and `error`. Every live message has:
  - `fixtureId`, `event_ticker`, `ts` (OddsPapi send time, ms), `delay_ms` (now minus `ts`)
  - our fields: `odds` → `contracts[]` with `ticker`, `yes_bid`, `yes_ask`, sizes, order book; `scores` → `score`;
    `clocks` → `clock`; `fixtures` → `status`
  - `payload`: **the OddsPapi WebSocket payload itself**, unchanged except that `odds` / `bookmakers` are cut down to
    your tickers and exchange.
- **How it works:** the backend keeps **one** OddsPapi WebSocket per exchange, logged in with
  `bookmakers=[kalshi]` and no sport or match filter, so it receives every Kalshi match OddsPapi streams, and
  sends each message only to the clients subscribed to that match. Subscribing never reconnects to OddsPapi. The
  connection opens with the first client and closes 30 s after the last one leaves. It uses 1 of the 8 OddsPapi
  connections per key, whatever the number of clients.
- **Measured 2026-12-07:** one Kalshi-only OddsPapi connection carried ~600 matches (all sports), ~320
  messages/s, ~0.7 MB/s, no disconnects; through `/ws/stream`, odds arrived a median 146 ms after OddsPapi sent
  them (p95 640 ms, the first second after connecting is slower).
- `GET /ws/stream/status`: clients, matches and tickers followed, and the OddsPapi connection state per exchange.

```js
const ws = new WebSocket("ws://localhost:8000/ws/stream?exchange=kalshi");
ws.onopen = () => ws.send(JSON.stringify({action: "subscribe", tickers: ["KXSRBSLGAME-26DEC07RDNIMT-RDN"]}));
ws.onmessage = (e) => {
  const m = JSON.parse(e.data);
  if (m.type === "odds") m.contracts.forEach(c => console.log(c.ticker, c.yes_bid, c.yes_ask, m.delay_ms));
  if (m.type === "scores") console.log("score", m.score);
};
```
```bash
websocat "ws://localhost:8000/ws/stream?exchange=kalshi"
{"action": "subscribe", "tickers": ["KXSRBSLGAME-26DEC07RDNIMT-RDN"]}
```

Which WebSocket to use: `/ws/stream` for your own client (many tickers, change them any time). `/ws/contract`
for one match with tickers fixed in the URL (used by `scripts.contract_watch`). `/ws/live` for everything from
the background stream (needs `BACKGROUND_JOBS_ENABLED=true`).

### Full OddsPapi API (`/oddspapi/*`)

All 32 OddsPapi REST endpoints, one-to-one: `GET /oddspapi/<path>` = `https://v5.oddspapi.io/en/<path>`, with the
same parameter names as https://docs.oddspapi.io (e.g. `fixtureId`, `sportId`, `oddsIds`). The response is passed
through untouched, and so are vendor errors (see "Vendor errors" above).

| Swagger section | Endpoints |
|---|---|
| Reference data | `sports`, `bookmakers`, `tournaments`, `seasons`, `participants`, `players`, `venues`, `markets`, `periods`, `currencies` |
| Fixtures | `fixtures`, `fixtures/today`, `fixtures/live`, `fixtures/mapping` |
| Odds (current) | `fixtures/odds`, `fixtures/odds/main`, `fixtures/odds/parlay`, `fixtures/odds/sgp` |
| History | `fixtures/odds/historical`, `fixtures/odds/clv`, `fixtures/settlement` |
| Futures | `futures`, `futures/live`, `futures/odds`, `futures/odds/clv`, `futures/odds/historical`, `futures/mapping`, `futures/settlement` |
| Media | `media/bookmakers/{slug}`, `media/categories/{category}`, `media/tournaments/{id}`, `media/participants/{id}` (redirect to the image) |

Not available on our trial key (tested 2026-12-07): `fixtures/odds/parlay`, `fixtures/odds/sgp`, `futures/odds`,
`futures/odds/clv`, `futures/odds/historical` (403 `channel_not_allowed`); `fixtures/settlement` (502 from
OddsPapi); `futures/settlement` (422, "not yet serving results"); `periods` (404 from OddsPapi). Past matches
can't be listed: `/fixtures` drops finished matches.

```bash
curl "http://localhost:8000/oddspapi/fixtures/live?sportId=11&bookmakers=kalshi"
curl "http://localhost:8000/oddspapi/fixtures/odds?fixtureId=FIXTURE_ID&bookmakers=kalshi"
curl "http://localhost:8000/oddspapi/fixtures/odds/historical?fixtureId=FIXTURE_ID&oddsIds=ODDS_ID"
curl "http://localhost:8000/oddspapi/fixtures/odds/clv?fixtureId=FIXTURE_ID&oddsIds=ODDS_ID"
curl "http://localhost:8000/oddspapi/fixtures/mapping?bookmaker=kalshi&bookmakerFixtureIds=KXSRBSLGAME-26DEC07RDNIMT"
```

### MasterContract.csv (every contract on the exchanges)

| Request | What it does |
|---|---|
| `POST /exchanges/master-contract` | Fetches every contract from OddsPapi and saves `MasterContract.csv` |
| `GET /exchanges/master-contract` | Downloads the saved CSV (save it outside the project folder) |
| `GET /exchanges/master-contract/json` | The saved CSV as JSON, with filters (`exchange`, `sport_id`, `fixture_id`, `ticker`, `market_type`, `status`, `active`, `search`) and **cursor pagination** (`limit` ≤ 5000; pass `next_cursor` back as `cursor` until `has_more` is false). Whole file = 28 pages of 5,000 in ~21 s, every page equally fast; a rebuild between pages returns 409. No OddsPapi calls. Loop examples in usage.md 7b |

A contract is one outcome of one market of one match on one exchange, e.g. Kalshi
`KXTFF1LIGTOTAL-26NOV28BANBAT-3:yes` = "Over 2.5 goals, Bandirmaspor vs Batman Petrolspor". Primary key
`odds_id` = `fixtureId:exchange:outcomeId:playerId`.

Query parameters (all optional): `exchanges` (default `EXCHANGES`), `sport_ids` (default `SPORT_IDS`),
`status` (`all` / `upcoming` / `live`; finished matches are always skipped), `max_fixtures` (per sport, for
quick tests), `replace_all` (default `false`: only the rows for the requested exchanges and sports are
replaced, other rows in the file are kept).

Columns: match details (sport, tournament, start time, status, home and away teams), the exchange's own
ids (`bookmaker_fixture_id`, `bookmaker_market_id`, `bookmaker_outcome_id`, `bookmaker_lay_outcome_id`,
`fixture_path`), the market (`market_type`, `market_name`, `period`, `handicap`, `outcome_name`,
`player_id`), prices (`price`, `implied_probability`, best back and lay price, cents and size, the full
order book as JSON in `back_levels` and `lay_levels`) and timestamps.

Measured 2026-11-28 (all 5 exchanges, soccer + basketball + NFL): 2,741 fixtures → **272k contracts,
about 250 MB, 5.7 minutes**, peak server memory about 190 MB (rows are written to disk as they arrive).
One `/fixtures/odds` call per fixture, paced at about 8 requests per second. The file is gitignored. If
it is open in Excel, the save fails with 423. Excel also shows long Polymarket token ids in scientific
notation, so import them as text.

```bash
curl -X POST "http://localhost:8000/exchanges/master-contract?exchanges=kalshi&sport_ids=10&max_fixtures=20"
curl -X POST "http://localhost:8000/exchanges/master-contract"                  # everything
curl "http://localhost:8000/exchanges/master-contract/json?exchange=kalshi&status=live&limit=50"   # as JSON
```

### OddsPapi payload notes (verified 2026-11-17)
- v5 fixtures are **nested**: `sport.sportId`, `tournament.tournamentName`, `participants.participant1Name`,
  `status.statusId`, `startTime` (epoch seconds). `services/normalize.py::parse_oddspapi_fixture` reads nested fields
  and falls back to flat ones.
- `/fixtures/live` and `/fixtures/today` **require** `sportId` or `tournamentId` (400 otherwise).
- Each fixture's `bookmakers.<slug>` block already includes `bookmakerFixtureId`, `fixturePath`, `hasOdds`, `staleOdds`,
  so `/fixtures/mapping` calls are often unnecessary.
- Odds response: `odds.<bookmaker>.<outcomeKey>` → `price`, `limit`, `meta.back[]` / `meta.lay[]` (price, cents, size),
  `bookmakerMarketId`, `bookmakerOutcomeId`, `betslip` URL.
- WebSocket login takes `sportIds`, `tournamentIds`, `fixtureIds`, `bookmakers` filters and
  `receiveType` (`json` | `binary` | `zstd` | `zstd-dict`). We send `sportIds` + `bookmakers` (`Settings.ws_filters`).

---

## 4. Vendor 2: SportsDataIO (scores and stats)

| | |
|---|---|
| Base URL | `https://api.sportsdata.io` |
| Key | `SPORTSDATAIO_API_KEY` (**not configured yet**) |
| Trial coverage | Soccer for UEFA Champions League (competition 3) only, plus NBA / MLB / NHL |
| Code | `app/providers/sportsdataio.py`, `app/api/stats.py` |

### Endpoints (Swagger → *SportsDataIO - …*)

```bash
curl "http://localhost:8000/stats/soccer/competitions"
curl "http://localhost:8000/stats/soccer/games?competition=3&day=2026-11-25"   # schedule + live/final scores
curl "http://localhost:8000/stats/soccer/box-scores?day=2026-11-25"            # player & team stats
curl "http://localhost:8000/stats/soccer/box-score/GAME_ID"
curl "http://localhost:8000/stats/soccer/lineups?day=2026-11-25"
curl "http://localhost:8000/stats/soccer/injuries"
curl "http://localhost:8000/stats/nba/games?day=2026-11-25"                    # nba | mlb | nhl
curl "http://localhost:8000/stats/nba/injuries"
curl "http://localhost:8000/vendors/sportsdataio/v4/soccer/scores/json/Competitions"   # raw passthrough
```
Payload shapes are **not verified yet**. Once the key is in, run `scripts.test_apis`, check `samples/`, and tighten
`services/normalize.py::parse_sportsdataio_soccer_game`.

---

## 5. Our backend (combines both vendors)

### Market lifecycle (automated)

```
SCHEDULED ──(start ≤ 24h & exchange markets found)──► ACTIVE ──► LIVE ──► FINISHED
    │                     └─(no markets yet)──► PENDING_MAPPING (retried every 5 min)
    ├── vendor cancels/removes ──────────────► CANCELLED (reinstated if vendor restores it)
    └── start moved > 12h out ───────────────► POSTPONED ──(back inside window)──► SCHEDULED → ACTIVE
        start moved outside window ──────────► SCHEDULED (deactivated)
```

Background jobs (run when `BACKGROUND_JOBS_ENABLED=true` and `ODDSPAPI_API_KEY` is set):

| Job | Every | Does |
|---|---|---|
| `sync_fixtures` | 10 min | Pulls fixtures for `SPORT_IDS` listed on your `EXCHANGES`, upserts them, applies cancel/postpone/reschedule rules (~2,270 fixtures seen per run) |
| `activate_markets` | 5 min | For matches starting within 24 h: finds which exchanges price them, stores the exchange ids, sets ACTIVE / PENDING_MAPPING. **Slow: about 1 s per fixture** |
| WebSocket consumer | live | OddsPapi `fixtures`, `scores`, `odds` → DB + live hub; auto-reconnect with resume cursors |
| `flush_latency` | 1 min | Saves per-minute latency stats (p50/p95/max) |

Run them by hand: `POST /admin/sync-fixtures`, `POST /admin/activate-markets`,
`POST /admin/link-sportsdataio` (fuzzy-links SportsDataIO games to our fixtures by team names and kick-off time).

### Fixture API
```bash
curl "http://localhost:8000/fixtures?lifecycle=ACTIVE"
curl "http://localhost:8000/fixtures?sport_id=10&limit=20"
curl "http://localhost:8000/fixtures/FIXTURE_ID"          # detail: scores + lifecycle audit trail
```

### Live WebSocket for the frontend
`ws://localhost:8000/ws/live?fixture_id=<oddspapi id>` for one match, or `ws://localhost:8000/ws/live` for everything.
Needs background jobs on (the OddsPapi stream feeds it). For one match or contract **without** background jobs,
use `ws://localhost:8000/ws/contract` (section 3).

```js
const ws = new WebSocket("ws://localhost:8000/ws/live?fixture_id=FIXTURE_ID");
ws.onmessage = (e) => {
  const msg = JSON.parse(e.data); // msg.type: "scores" | "fixtures" | "odds" | "lifecycle" | "heartbeat"
  console.log(msg.type, msg.payload);
};
```

### Vendor evaluation metrics
```bash
curl http://localhost:8000/metrics/latency
curl "http://localhost:8000/metrics/latency/history?provider=oddspapi"
```
REST latency is round-trip time. WebSocket latency is `now - vendor ts`.

---

## 6. Project structure

```
app/
  main.py               FastAPI app, Swagger description, startup of jobs + WebSocket
  config.py             Settings from .env (incl. ws_filters)
  models.py             Fixture, ExchangeMarket, LifecycleEvent, LatencySummary
  db.py                 SQLAlchemy async engine (SQLite default, Postgres via DATABASE_URL)
  providers/
    base.py             HTTP client with retries, 429 handling, latency recording
    oddspapi.py         OddsPapi v5 REST client                       ← vendor 1
    sportsdataio.py     SportsDataIO REST client                      ← vendor 2
  services/
    oddspapi_ws.py      OddsPapi WebSocket consumer (login filters, resume cursors)
    contracts.py        one match / contract: ticker lookup, snapshot, history, live message shaping
    contract_stream.py  shared per-match OddsPapi WebSocket connections for /ws/contract
    ticker_stream.py    one OddsPapi WebSocket per exchange, routed to /ws/stream subscribers
    master_contract.py  MasterContract.csv builder
    jobs.py             fixture sync, market activation, SportsDataIO linking, latency flush
    lifecycle.py        state machine rules (pure functions, unit tested)
    mapping.py          exchange id lookup + fuzzy cross-vendor matching
    normalize.py        vendor payload → canonical fields
    live_hub.py         in-process pub/sub for /ws/live
    latency.py          latency/staleness tracker
  api/
    tags.py             Swagger section names + descriptions (OddsPapi / SportsDataIO / Backend)
    exchanges.py        OddsPapi endpoints per exchange + MasterContract
    contracts.py        /contracts: one match / contract (snapshot, score, history)
    oddspapi_catalog.py /oddspapi/*: the full OddsPapi REST API (32 endpoints)
    docs_theme.py       dark, branded Swagger page at /docs
    live.py             /ws/stream, /ws/contract and /ws/live WebSockets
    stats.py            SportsDataIO endpoints
    vendors.py          raw passthrough for both vendors
    fixtures.py, admin.py, health.py   our backend
scripts/
  contract_watch.py         watch one match / contract live through /ws/contract
  test_apis.py              live vendor smoke test + report
  export_openapi.py         writes docs/openapi.json
  export_endpoints_csv.py   writes docs/api_endpoints.csv
docs/
  openapi.json              Swagger/OpenAPI spec (machine-readable API description)
  api_endpoints.csv         endpoint reference with real example responses
tests/                      pytest suite (vendors mocked with respx)
CLAUDE.md                   progress log, known issues, next steps
```

## 7. Configuration (`.env`)

| Variable | Current | Notes |
|---|---|---|
| `ODDSPAPI_API_KEY` | set | Vendor 1 |
| `SPORTSDATAIO_API_KEY` | empty | Vendor 2 |
| `EXCHANGES` | `kalshi,polymarket,polymarket.us,prophetx,limitless-ex` | OddsPapi bookmaker slugs to track |
| `SPORT_IDS` | `10,11,14` | Add `27` for cricket |
| `ODDSPAPI_WS_CHANNELS` | `fixtures,scores,odds` | Remove `odds` to avoid the backpressure disconnects (see CLAUDE.md) |
| `BACKGROUND_JOBS_ENABLED` | `false` | `true` = sync, activation and WebSocket run automatically |
| `ACTIVATION_WINDOW_HOURS` | `24` | Activate markets this long before start |
| `DATABASE_URL` | SQLite file | `postgresql+asyncpg://…` for Postgres |
| `CONTRACT_WS_MAX_UPSTREAMS` | `5` (default) | Matches `/ws/contract` can stream at once (OddsPapi allows 8 WebSockets per key) |
