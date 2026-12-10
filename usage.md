# API usage

Every endpoint of the OpinionKings sports data backend, with what it does and a ready-to-run `curl` command.

- Base URL: `http://localhost:8000` (start the server with `run project.bat`)
- Interactive docs: http://localhost:8000/docs
- `FIXTURE_ID` in the examples means an OddsPapi fixture id such as `id1000095576638890`. Get one from
  endpoint 3 (`oddspapi_id` field) or endpoint 20 (`oddspapi_id` field).
- Exchange values for `{exchange}`: `kalshi`, `polymarket`, `polymarket.us`, `prophetx`, `limitless-ex`,
  `draftkings-predictions`, `betfair-ex`, `matchbook`, `4casters`, `overtime.io`, `novig.us`, `gemini`, `myriad`,
  `robinhood`, `crypto.com` (the last five are not on our OddsPapi trial).
- Sport ids: `10` soccer, `11` basketball, `14` American football, `27` cricket.

**Test run on 2026-12-03.** Every endpoint was called against a live server. All OddsPapi and backend endpoints
returned `200`. All SportsDataIO endpoints returned `503 "API key not configured"` because
`SPORTSDATAIO_API_KEY` is not set yet. The measured times are in the "Tested" line under each endpoint.
The `/contracts`, `/ws/contract`, `/ws/stream` and `/oddspapi/*` endpoints were added and tested on 2026-12-07 (Part 0, Part 4, Part 5).

You never send the OddsPapi key: it is in `.env` and the server adds it to every vendor call.

---

## Part 0: Check one match / contract against Kalshi (step by step)

Start the server with `run project.bat` (background jobs can stay off). Turn your VPN on only for opening
kalshi.com; our backend does not call Kalshi.

**Step 1. Find a live match on Kalshi**
```bash
curl "http://localhost:8000/oddspapi/fixtures/live?sportId=11&bookmakers=kalshi"     # 10 soccer, 11 basketball, 14 NFL
```
In each item: `fixtureId`, team names, `scores.result`, `clock`, and `bookmakers.kalshi.bookmakerFixtureId`
(the Kalshi event ticker, e.g. `KXCBAGAME-26DEC070635BEDSHAX`) and `bookmakers.kalshi.fixturePath` (Kalshi page).

**Step 2. Get the match and its contracts by Kalshi ticker**
```bash
curl "http://localhost:8000/contracts/KXCBAGAME-26DEC070635BEDSHAX"
curl "http://localhost:8000/contracts/KXCBAGAME-26DEC070635BEDSHAX?ticker=KXCBAGAME-26DEC070635BEDSHAX-SHAX"   # one contract
```
**Step 3. Compare with kalshi.com** (open `fixture.exchange_url`, or search the ticker on Kalshi):

| Our field | On Kalshi |
|---|---|
| `fixture.score`, `fixture.clock` | score and game clock |
| `contracts[].ticker` | the market (e.g. `...-SHAX` = Shanxi to win) |
| `contracts[].yes_ask` | Yes price (buy Yes) |
| `contracts[].yes_bid` | best Yes bid (= 100¢ − the No price) |
| `contracts[].back_size` | contracts available at the Yes price |

On 2026-12-07 these matched Kalshi's own API exactly or to within 1¢. Prices move every second, so take our
reading and Kalshi's at the same moment.

**Step 4. Watch the same contract live**
```bash
.venv\Scripts\python -m scripts.contract_watch --fixture KXCBAGAME-26DEC070635BEDSHAX --ticker KXCBAGAME-26DEC070635BEDSHAX-SHAX
```
It prints the snapshot, then a line each time the Yes bid or ask changes: time (UTC), ticker, bid / ask,
size, delay. Score changes are printed too. Add `--clock` for the game clock, `--all` for every update and
`--save reports\watch.jsonl` to keep everything. Stop with Ctrl+C.

**Step 5. History of the contract**
```bash
curl "http://localhost:8000/contracts/KXCBAGAME-26DEC070635BEDSHAX/history?ticker=KXCBAGAME-26DEC070635BEDSHAX-SHAX&limit=200"
.venv\Scripts\python -m scripts.contract_watch --ticker KXCBAGAME-26DEC070635BEDSHAX-SHAX --history --history-limit 200
```
Returns every price change (oldest first) with time, price and implied probability, plus `opening` (first price)
and `closing` (price at kick-off). The second command sends the history first and then continues live.

### C1. Ticker → match
`GET /contracts/lookup?ticker=...&exchange=kalshi`
- Finds the OddsPapi fixture for an exchange ticker. Works with the main event ticker (`KX...GAME-...`) or one of
  its market tickers. OddsPapi maps only the `GAME` event; for spread and total tickers (`KX...SPREAD-...`,
  `KX...TOTAL-...`) the backend looks up the `GAME` ticker of the same match for you.
- Tested: 200, ~0.6 s.

```bash
curl "http://localhost:8000/contracts/lookup?ticker=KXSRBSLGAME-26DEC07RDNIMT"
```

### C2. Live snapshot of a match on one exchange
`GET /contracts/{fixture}`
- `fixture`: OddsPapi fixture id or the exchange's event ticker (upper or lower case).
- Query: `exchange` (default `kalshi`), `ticker` (comma list of market tickers), `odds_ids` (comma list of
  OddsPapi odds ids), `active_only` (`true` skips suspended contracts).
- Returns `fixture` (teams, tournament, status, `score`, `period_scores`, `clock`, `exchange_fixture_id`,
  `exchange_url`, suspended/stale flags, external ids) and `contracts[]` (`odds_id`, `ticker`, `side`,
  `market_name`, `outcome_name`, `handicap`, `yes_bid`, `yes_ask`, `price`, `implied_probability`,
  `back_size`, `lay_size`, `back_levels`, `lay_levels`, `limit`, `active`, `changed_at_utc`).
- Tested: 200, 0.6–4 s (16 contracts for a Serbian league match).

```bash
curl "http://localhost:8000/contracts/KXSRBSLGAME-26DEC07RDNIMT"
curl "http://localhost:8000/contracts/id1000021072083178?exchange=polymarket"
curl "http://localhost:8000/contracts/KXSRBSLGAME-26DEC07RDNIMT?ticker=KXSRBSLGAME-26DEC07RDNIMT-RDN,KXSRBSLGAME-26DEC07RDNIMT-TIE"
```

### C3. Score only
`GET /contracts/{fixture}/score`
- Score, period scores, clock, status. Doesn't use the odds endpoint (cheaper). 404 once OddsPapi drops a finished
  match.

```bash
curl "http://localhost:8000/contracts/KXSRBSLGAME-26DEC07RDNIMT/score"
```

### C4. Price history
`GET /contracts/{fixture}/history`
- Needs `ticker` or `odds_ids` (max 50 contracts). Optional `since` (epoch ms) and `limit` (last N changes per
  contract).
- Each contract: its current state, `opening`, `closing` (price at kick-off), `history_total` and `history[]`
  (`changed_at_utc`, `price`, `implied_probability`, `active`, `limit`).
- No order-book depth in history (OddsPapi doesn't keep it), so there is no historical bid.
- Tested: 200. One live soccer contract had 12,623 changes (~1.9 s without `limit`).

```bash
curl "http://localhost:8000/contracts/KXSRBSLGAME-26DEC07RDNIMT/history?ticker=KXSRBSLGAME-26DEC07RDNIMT-RDN&limit=100"
curl "http://localhost:8000/contracts/id1000021072083178/history?odds_ids=id1000021072083178:kalshi:101:0&since=1796648400000"
```

### C5. Live feed for one match / contract (WebSocket)
`WS /ws/contract`
- Query: `fixture` (fixture id or event ticker; optional when `ticker` or `odds_ids` is given), `exchange`
  (default `kalshi`), `ticker`, `odds_ids`, `history` (`true` = send past changes first; needs `ticker` or
  `odds_ids`), `history_limit`.
- Messages: `subscribed`, `snapshot` (same as C2), `history` (1,000 rows per message) and `history_complete`,
  then live `odds` (`contracts[]` like C2, plus `delay_ms`), `scores`, `clocks`, `fixtures` (status),
  `bookmakers` (exchange suspended / stale), `heartbeat` every 25 s, `error`.
- Doesn't need `BACKGROUND_JOBS_ENABLED`. Up to `CONTRACT_WS_MAX_UPSTREAMS` (5) matches at once; clients on the
  same match share one OddsPapi connection.
- Tested 2026-12-07: live odds 150–250 ms after OddsPapi sent them, clock ~150 ms.

```bash
.venv\Scripts\python -m scripts.contract_watch --fixture KXSRBSLGAME-26DEC07RDNIMT
websocat "ws://localhost:8000/ws/contract?fixture=KXSRBSLGAME-26DEC07RDNIMT&ticker=KXSRBSLGAME-26DEC07RDNIMT-RDN&history=true&history_limit=50"
```
```js
const ws = new WebSocket("ws://localhost:8000/ws/contract?fixture=KXSRBSLGAME-26DEC07RDNIMT&ticker=KXSRBSLGAME-26DEC07RDNIMT-RDN");
ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.type === "odds") console.log(m.contracts); };
```

### C6. Open live streams
`GET /ws/contract/status`
- One entry per match being streamed: subscribers, OddsPapi connection state, message counts, last error.

```bash
curl "http://localhost:8000/ws/contract/status"
```

---

## Part 1: OddsPapi (prediction-market exchanges)

### 1. List sports
`GET /exchanges/sports`
- Lists every sport OddsPapi covers, with its `sportId`, `slug` and name.
- Use it to find the `sport_id` for other calls (for example cricket = 27).
- Tested: 200, 59 sports, ~640 ms.

```bash
curl "http://localhost:8000/exchanges/sports"
```

### 2. List exchanges
`GET /exchanges`
- Lists the exchanges (OddsPapi "bookmakers") on our account with their metadata: `slug`, `active`,
  `websocketLive`, available countries and so on.
- Tested: 200, 8 exchanges, ~210 ms.

```bash
curl "http://localhost:8000/exchanges"
```

### 3. Fixtures on one exchange
`GET /exchanges/{exchange}/fixtures`
- Lists the matches that have markets on the chosen exchange.
- Query parameters:
  - `sport_id`: OddsPapi sport id (default `10`, soccer).
  - `status`: `all` (default), `upcoming` or `live`.
  - `tournament_id`: optional, limits to one tournament.
  - `raw`: `true` returns the untouched OddsPapi payload, which includes
    `bookmakers.<exchange>.bookmakerFixtureId`, `hasOdds`, `fixturePath`.
- Default response is our normalized shape: `oddspapi_id`, sport, tournament, `home`, `away`, start time, status.
- Tested: 200. Kalshi soccer upcoming = 676 matches (~770 ms). Kalshi cricket upcoming = 35 matches.
  Polymarket basketball live = 0 (none live at test time).

```bash
curl "http://localhost:8000/exchanges/kalshi/fixtures?sport_id=10&status=upcoming"
curl "http://localhost:8000/exchanges/polymarket/fixtures?sport_id=11&status=live"
curl "http://localhost:8000/exchanges/kalshi/fixtures?sport_id=27&status=upcoming"
curl "http://localhost:8000/exchanges/kalshi/fixtures?sport_id=10&status=all&tournament_id=955"
curl "http://localhost:8000/exchanges/kalshi/fixtures?sport_id=10&status=upcoming&raw=true"
```

### 4. Odds for one match on one exchange
`GET /exchanges/{exchange}/fixtures/{fixture_id}/odds`
- Returns current prices for every market of the match on that exchange.
- Each contract has `price`, `limit`, back/lay order-book depth (`meta.back[]`, `meta.lay[]` with price,
  cents and size), the exchange's own market and outcome ids, and a betslip link.
- Tested: 200, ~190 ms.

```bash
curl "http://localhost:8000/exchanges/kalshi/fixtures/FIXTURE_ID/odds"
```

### 5. Exchange's own id for a match
`GET /exchanges/{exchange}/mapping`
- Converts OddsPapi fixture ids into the exchange's own id for the match.
- `fixture_ids` (required): one id or a comma-separated list.
- Tested: 200, ~300 ms. Example result: Kalshi `KXSAUDIPLGAME-26DEC03SHAITT`.

```bash
curl "http://localhost:8000/exchanges/kalshi/mapping?fixture_ids=FIXTURE_ID"
curl "http://localhost:8000/exchanges/polymarket/mapping?fixture_ids=FIXTURE_ID_1,FIXTURE_ID_2"
```

### 6. Build MasterContract.csv
`POST /exchanges/master-contract`
- Fetches every contract (one outcome of one market of one match on one exchange) and saves it to
  `MasterContract.csv` (path set by `MASTER_CONTRACT_PATH`).
- Each row has the match details, the exchange's own ids, the market and outcome, the price, the implied
  probability, the best back and lay, and the full order book as JSON.
- Query parameters (all optional):
  - `exchanges`: comma list, default `EXCHANGES` from `.env`.
  - `sport_ids`: comma list, default `SPORT_IDS` from `.env`.
  - `status`: `all` (default), `upcoming` or `live`. Finished matches are always skipped.
  - `max_fixtures`: cap per sport, for quick tests.
  - `replace_all`: `false` (default) replaces only the rows for these exchanges and sports and keeps the rest
    of the file. `true` rewrites the whole file.
- Returns a summary: rows written, rows kept, counts by exchange and sport, errors, `duration_sec`. The same
  summary is written to the server log.
- Full run takes about 6 minutes (272k rows, ~250 MB).
- Errors: `409` if a build is already running, `423` if the file is open in Excel, `422` for an unknown
  exchange or a non-numeric sport id.
- Tested: 200. Kalshi soccer with `max_fixtures=3` gave 68 contracts in 2.2 s.

```bash
curl -X POST "http://localhost:8000/exchanges/master-contract?exchanges=kalshi&sport_ids=10&max_fixtures=3"
curl -X POST "http://localhost:8000/exchanges/master-contract?exchanges=kalshi,polymarket&sport_ids=10,11&status=upcoming"
curl -X POST "http://localhost:8000/exchanges/master-contract"
curl -X POST "http://localhost:8000/exchanges/master-contract?replace_all=true"
```

### 7. Download MasterContract.csv
`GET /exchanges/master-contract`
- Downloads the last saved `MasterContract.csv`. Build it first with endpoint 6, otherwise you get 404.
- Tested: 200, CSV file.

```bash
curl -o "$env:USERPROFILE\Downloads\MasterContract.csv" "http://localhost:8000/exchanges/master-contract"   # PowerShell
```
Save the download **outside the project folder**. `curl -o MasterContract.csv` run inside the project folder
overwrites the file the server is sending and leaves a broken 64 KB file (rebuild with endpoint 6 if that happens).
You rarely need this download: the build already saves the file in the project folder.

### 7b. MasterContract as JSON (cursor pagination)
`GET /exchanges/master-contract/json`
- The saved `MasterContract.csv` as JSON: one object per contract, same columns as the CSV. Numbers, true/false
  and the order book (`back_levels`, `lay_levels`) are typed; empty cells are `null`. Does not call OddsPapi.
- Filters (all optional, combine freely): `exchange`, `sport_id`, `fixture_id`, `ticker` (Kalshi event, market or
  contract ticker), `market_type` (`1x2`, `spreads`, `totals`, ...), `status` (`live` / `upcoming`), `active`
  (`true` = open for trading), `search` (team, tournament or country name).
- **Cursor pagination:** `limit` (default 1000, max 5000) rows per page. The response has `rows`, `returned`,
  `has_more` and `next_cursor`. For the next page call again with `cursor=<next_cursor>` and the **same filters**.
  Stop when `has_more` is `false` (`next_cursor` is `null`). `include_total=true` adds `matched_total` (counts the
  whole file, ~1.5 s extra; ask once on the first page).
- The cursor remembers where in the file the next page starts, so every page is equally fast, and it is tied to
  one build of the file: if `POST /exchanges/master-contract` rebuilds it while you are paging, the next call
  returns `409` (start again without `cursor`). `400` = cursor invalid or filters changed.
- Tested 2026-12-07 on the full file (137,695 contracts, 127 MB): all of it in 28 pages of 5,000, every contract
  exactly once, 21 s in total (0.4-0.8 s per page).

```bash
curl "http://localhost:8000/exchanges/master-contract/json?limit=5&include_total=true"
curl "http://localhost:8000/exchanges/master-contract/json?limit=5&cursor=PASTE_next_cursor_HERE"
curl "http://localhost:8000/exchanges/master-contract/json?exchange=kalshi&status=live&limit=50"
curl "http://localhost:8000/exchanges/master-contract/json?ticker=KXSAUDIPLGAME-26DEC07ABHAKH"
curl "http://localhost:8000/exchanges/master-contract/json?search=Radnicki&market_type=1x2"
```

**All contracts in one go** (PowerShell; saves every page into one JSON file outside the project folder):
```powershell
$url = "http://localhost:8000/exchanges/master-contract/json"; $all = @(); $cursor = $null
do {
  $q = @{ limit = 5000 }; if ($cursor) { $q.cursor = $cursor }
  $page = Invoke-RestMethod $url -Body $q
  $all += $page.rows; $cursor = $page.next_cursor
  Write-Host "$($all.Count) rows"
} while ($page.has_more)
$all | ConvertTo-Json -Depth 5 -Compress | Out-File "$env:USERPROFILE\Downloads\MasterContract.json" -Encoding utf8
```
The same loop in JavaScript (frontend):
```js
let cursor = null, rows = [];
do {
  const u = new URL("http://localhost:8000/exchanges/master-contract/json");
  u.searchParams.set("limit", 5000); if (cursor) u.searchParams.set("cursor", cursor);
  const page = await (await fetch(u)).json();
  rows.push(...page.rows); cursor = page.next_cursor;
} while (cursor);
```

### 8. Raw OddsPapi passthrough
`GET /vendors/oddspapi/{path}`
- Forwards any GET to `https://v5.oddspapi.io/en/{path}` with all query parameters, and returns the response
  untouched. The API key is added on the server and never exposed.
- For exploring the API during the trial. Remove before production.
- `/fixtures/today` and `/fixtures/live` need `sportId` (400 without it).
- Tested: 200, 166 fixtures for soccer today, ~260 ms.

```bash
curl "http://localhost:8000/vendors/oddspapi/fixtures/today?sportId=10"
curl "http://localhost:8000/vendors/oddspapi/fixtures/live?sportId=10"
curl "http://localhost:8000/vendors/oddspapi/fixtures?sportId=10&bookmakers=kalshi"
curl "http://localhost:8000/vendors/oddspapi/markets?sportId=10"
curl "http://localhost:8000/vendors/oddspapi/tournaments?sportId=27"
curl "http://localhost:8000/vendors/oddspapi/bookmakers"
```

---

## Part 2: SportsDataIO (scores and stats)

All of these return `503 {"detail": "API key not configured - set it in .env"}` until `SPORTSDATAIO_API_KEY` is
set (tested 2026-12-03). `competition` defaults to `SPORTSDATAIO_SOCCER_COMPETITION` (trial: `3` = UEFA
Champions League). `day` is `YYYY-MM-DD` and defaults to today.

### 9. Soccer competitions
`GET /stats/soccer/competitions`
- Lists the soccer competitions available on our SportsDataIO plan.

```bash
curl "http://localhost:8000/stats/soccer/competitions"
```

### 10. Soccer games for a date
`GET /stats/soccer/games`
- Schedule for the day with live and final scores.
- Query: `competition`, `day`.

```bash
curl "http://localhost:8000/stats/soccer/games?competition=3&day=2026-12-03"
```

### 11. Soccer box scores for a date
`GET /stats/soccer/box-scores`
- Live box scores for every game of the day: team and player stats.
- Query: `competition`, `day`.

```bash
curl "http://localhost:8000/stats/soccer/box-scores?competition=3&day=2026-12-03"
```

### 12. Soccer box score for one game
`GET /stats/soccer/box-score/{game_id}`
- Box score for one game. `game_id` is the SportsDataIO `GameId` (from endpoint 10).
- Query: `competition`.

```bash
curl "http://localhost:8000/stats/soccer/box-score/GAME_ID?competition=3"
```

### 13. Soccer lineups for a date
`GET /stats/soccer/lineups`
- Projected and confirmed lineups for the day.
- Query: `competition`, `day`.

```bash
curl "http://localhost:8000/stats/soccer/lineups?competition=3&day=2026-12-03"
```

### 14. Soccer injuries
`GET /stats/soccer/injuries`
- Injured players in the competition.
- Query: `competition`.

```bash
curl "http://localhost:8000/stats/soccer/injuries?competition=3"
```

### 15. NBA / MLB / NHL games for a date
`GET /stats/{league}/games`
- Games with scores for the day. `league` is `nba`, `mlb` or `nhl`.
- Query: `day`.

```bash
curl "http://localhost:8000/stats/nba/games?day=2026-12-03"
curl "http://localhost:8000/stats/nhl/games?day=2026-12-03"
```

### 16. NBA / MLB / NHL injuries
`GET /stats/{league}/injuries`
- Injured players in the league. `league` is `nba`, `mlb` or `nhl`.

```bash
curl "http://localhost:8000/stats/nba/injuries"
```

### 17. Raw SportsDataIO passthrough
`GET /vendors/sportsdataio/{path}`
- Forwards any GET to `https://api.sportsdata.io/{path}` and returns the response untouched. The key is added on
  the server. For the trial only; remove before production.

```bash
curl "http://localhost:8000/vendors/sportsdataio/v4/soccer/scores/json/Competitions"
```

---

## Part 3: Our backend

### 18. Sync fixtures (admin)
`POST /admin/sync-fixtures`
- Pulls fixtures for `SPORT_IDS` that are listed on our `EXCHANGES`, saves them in our database and applies the
  lifecycle rules (cancelled, postponed, rescheduled, live, finished).
- Runs every 10 minutes by itself when `BACKGROUND_JOBS_ENABLED=true`.
- Returns `seen`, `upserted`, `errors`.
- Tested: 200, 2,525 seen, 1,047 upserted, 3.3 s.

```bash
curl -X POST "http://localhost:8000/admin/sync-fixtures"
```

### 19. Activate markets (admin)
`POST /admin/activate-markets`
- For matches that start within `ACTIVATION_WINDOW_HOURS` (24 h): finds which exchanges price them, stores
  each exchange's own id and market count, and sets the match to `ACTIVE`, or `PENDING_MAPPING` if no
  exchange prices it yet.
- Runs every 5 minutes by itself when `BACKGROUND_JOBS_ENABLED=true`.
- Returns `checked`, `activated`, `pending_mapping`, `errors`.
- **Slow**: about 1.3 s per match (one odds call plus one mapping call per exchange).
- Tested: 200, 205 checked, 204 activated, 1 pending, **273 s**.

```bash
curl -X POST "http://localhost:8000/admin/activate-markets"
```

### 20. List our fixtures
`GET /fixtures`
- Lists matches stored in our database, ordered by start time. Each has its lifecycle state, scores, and the
  exchanges it is listed on (`markets[]` with `exchange`, `exchange_fixture_id`, `market_count`).
- Query parameters:
  - `lifecycle`: `SCHEDULED`, `PENDING_MAPPING`, `ACTIVE`, `LIVE`, `FINISHED`, `CANCELLED` or `POSTPONED`.
  - `sport_id`: OddsPapi sport id.
  - `limit`: default 200.
- The database is filled by endpoints 18 and 19 (or the background jobs).
- Tested: 200, ~10 ms.

```bash
curl "http://localhost:8000/fixtures"
curl "http://localhost:8000/fixtures?lifecycle=ACTIVE"
curl "http://localhost:8000/fixtures?sport_id=10&limit=20"
curl "http://localhost:8000/fixtures?lifecycle=LIVE&sport_id=11"
```

### 21. One fixture in detail
`GET /fixtures/{fixture_id}`
- One match from our database. `fixture_id` is either the OddsPapi id or our internal numeric `id`.
- Adds `scores` (latest score payload) and `events` (lifecycle audit trail: from state, to state, reason, time)
  to the fields of endpoint 20.
- Returns 404 if the match is not in our database.
- Tested: 200. After activation the example showed Kalshi, Polymarket and Polymarket US ids and a
  `SCHEDULED → ACTIVE` event.

```bash
curl "http://localhost:8000/fixtures/FIXTURE_ID"
curl "http://localhost:8000/fixtures/1702"
```

### 22. Link SportsDataIO games (admin)
`POST /admin/link-sportsdataio`
- Matches SportsDataIO soccer games to our fixtures by team names and kick-off time (fuzzy match) and stores
  the SportsDataIO game id on the fixture.
- Query: `day` (`YYYY-MM-DD`, default today).
- Tested: 503, needs `SPORTSDATAIO_API_KEY`.

```bash
curl -X POST "http://localhost:8000/admin/link-sportsdataio"
curl -X POST "http://localhost:8000/admin/link-sportsdataio?day=2026-12-03"
```

### 23. Health
`GET /health`
- Server status, whether each vendor key is configured, the OddsPapi WebSocket status (connected, channels,
  message counts, last error; `null` when background jobs are off) and the number of `/ws/live` subscribers.
- Tested: 200, ~1 ms.

```bash
curl "http://localhost:8000/health"
```

### 24. Live latency
`GET /metrics/latency`
- Latency per vendor and call type over a rolling window: sample count, errors, p50, p95, max and seconds
  since the last call. REST = round-trip time. WebSocket (`ws:*`) = now minus the vendor timestamp.
- Empty until some vendor calls have been made since the server started.
- Tested: 200.

```bash
curl "http://localhost:8000/metrics/latency"
```

### 25. Latency history
`GET /metrics/latency/history`
- Saved per-minute latency summaries (p50, p95, max, count, errors), newest first. Used for the vendor
  comparison report.
- Query: `provider` (`oddspapi` or `sportsdataio`), `limit` (default 500).
- Tested: 200.

```bash
curl "http://localhost:8000/metrics/latency/history"
curl "http://localhost:8000/metrics/latency/history?provider=oddspapi&limit=100"
```

### 26. Live stream for the frontend (WebSocket)
`WS /ws/live`
- Pushes live updates to the frontend: `scores`, `fixtures`, `odds`, `lifecycle` messages, and a `heartbeat`
  every 25 s when nothing else is sent.
- `?fixture_id=FIXTURE_ID` for one match (the first message is the latest snapshot, if there is one). Leave it
  out to receive every match.
- Needs `BACKGROUND_JOBS_ENABLED=true` for scores and odds, because the OddsPapi WebSocket feeds it.
  Lifecycle messages also come from endpoints 18 and 19.
- Tested: connected, received `{"type":"heartbeat"}` (background jobs were off).
- `curl` can't hold a WebSocket open, so use the included client or `websocat`:

```bash
python -m scripts.live_client --url ws://localhost:8000/ws/live --seconds 60
python -m scripts.live_client --url ws://localhost:8000/ws/live --fixture-id FIXTURE_ID
websocat "ws://localhost:8000/ws/live?fixture_id=FIXTURE_ID"
```

### Docs endpoints
- `GET /docs`: Swagger UI. `GET /redoc`: ReDoc. `GET /openapi.json`: OpenAPI spec.

```bash
curl "http://localhost:8000/openapi.json"
```

---

## Part 4: The full OddsPapi API (`/oddspapi/*`)

Every OddsPapi REST endpoint, one-to-one: `GET http://localhost:8000/oddspapi/<path>` calls
`https://v5.oddspapi.io/en/<path>` with the same parameters (names as in https://docs.oddspapi.io), adds the key,
and returns the response untouched. Vendor errors come back unchanged too: OddsPapi's own HTTP status and JSON body,
plus the header `X-Error-Source: oddspapi` (see README, "Vendor errors"). Results of the test on 2026-12-07 are in the last column.

| # | Endpoint | Main parameters | Tested |
|---|---|---|---|
| O1 | `/oddspapi/sports` | `sportIds` | 200 |
| O2 | `/oddspapi/bookmakers` | `bookmakers`, `playerProps` | 200 |
| O3 | `/oddspapi/tournaments` | `sportId` or `tournamentIds` | 200 |
| O4 | `/oddspapi/seasons` | `seasonIds` or `tournamentId` | 200 |
| O5 | `/oddspapi/participants` | `participantIds`, `sportId`, `playerId` | 200 |
| O6 | `/oddspapi/players` | `playerIds`, `participantId`, `sportId` | 200 |
| O7 | `/oddspapi/venues` | `venueIds` (required) | 200 |
| O8 | `/oddspapi/markets` | `marketIds`, `sportId`, `outcomeIds` | 200 |
| O9 | `/oddspapi/periods` | – | 404 (from OddsPapi) |
| O10 | `/oddspapi/currencies` | `currency` | 200 |
| O11 | `/oddspapi/fixtures` | `fixtureIds`, `sportId`, `tournamentId`, `bookmakers`, `startTimeFrom`, `startTimeTo` | 200 |
| O12 | `/oddspapi/fixtures/today` | `sportId` or `tournamentId`, `bookmakers` | 200 |
| O13 | `/oddspapi/fixtures/live` | `sportId` or `tournamentId`, `bookmakers` | 200 |
| O14 | `/oddspapi/fixtures/mapping` | `bookmaker`, `fixtureIds` or `bookmakerFixtureIds` | 200 |
| O15 | `/oddspapi/fixtures/odds` | `fixtureId` (required), `bookmakers`, `since`, `marketActive`, `mainLine` | 200 |
| O16 | `/oddspapi/fixtures/odds/main` | `tournamentId` or `fixtureIds` (max 100), `bookmakers`, `since` | 200 |
| O17 | `/oddspapi/fixtures/odds/parlay` | `oddsIds` (required) | 403 (from OddsPapi, not on trial) |
| O18 | `/oddspapi/fixtures/odds/sgp` | `oddsIds` (required) | 403 (from OddsPapi, not on trial) |
| O19 | `/oddspapi/fixtures/odds/historical` | `fixtureId` (required), `bookmaker` or `oddsIds` | 200 (2.8 MB for one contract) |
| O20 | `/oddspapi/fixtures/odds/clv` | `fixtureId` (required), `bookmakers`, `oddsIds` | 200 |
| O21 | `/oddspapi/fixtures/settlement` | `fixtureId` (required), `outcomeId`, `playerId` | 502 (from OddsPapi) |
| O22 | `/oddspapi/futures` | `futureIds`, `sportId`, `tournamentId`, `startTimeFrom`, `startTimeTo` | 200 |
| O23 | `/oddspapi/futures/live` | `sportId`, `tournamentId`, `bookmakers` | 200 |
| O24 | `/oddspapi/futures/odds` | `futureId` (required), `bookmakers`, `since`, `mainLines`, `includeFuture` | 403 (from OddsPapi, not on trial) |
| O25 | `/oddspapi/futures/odds/clv` | `futureId` (required), `bookmakers`, `oddsIds` | 403 (from OddsPapi, not on trial) |
| O26 | `/oddspapi/futures/odds/historical` | `futureId` (required), `bookmakers` or `oddsIds` | 403 (from OddsPapi, not on trial) |
| O27 | `/oddspapi/futures/mapping` | `bookmaker` (required), `futureIds` or `bookmakerFutureIds` | 200 |
| O28 | `/oddspapi/futures/settlement` | `futureId` (required) | 422 (from OddsPapi, "not yet serving results") |
| O29 | `/oddspapi/media/bookmakers/{slug}` | – | 307 redirect to the logo |
| O30 | `/oddspapi/media/categories/{category}` | – | 307 redirect to the icon |
| O31 | `/oddspapi/media/tournaments/{tournamentId}` | – | 307 redirect to the image |
| O32 | `/oddspapi/media/participants/{participantId}` | – | 307 redirect to the image |

Live data: O13 (live matches with score and clock), O15 (prices and order book). History: O19 (every price change),
O20 (opening and closing price). OddsPapi can't list past matches: `/fixtures` drops them once finished.

```bash
curl "http://localhost:8000/oddspapi/fixtures/live?sportId=10&bookmakers=kalshi"
curl "http://localhost:8000/oddspapi/fixtures/odds?fixtureId=FIXTURE_ID&bookmakers=kalshi"
curl "http://localhost:8000/oddspapi/fixtures/odds/historical?fixtureId=FIXTURE_ID&oddsIds=FIXTURE_ID:kalshi:101:0"
curl "http://localhost:8000/oddspapi/fixtures/odds/clv?fixtureId=FIXTURE_ID&bookmakers=kalshi"
curl "http://localhost:8000/oddspapi/fixtures/mapping?bookmaker=kalshi&bookmakerFixtureIds=KXSRBSLGAME-26DEC07RDNIMT"
curl "http://localhost:8000/oddspapi/markets?outcomeIds=101,102,103"
curl "http://localhost:8000/oddspapi/fixtures?sportId=11&bookmakers=kalshi&startTimeFrom=1796650000&startTimeTo=1796736400"
```

---

## Part 5: Live feed for any tickers (`WS /ws/stream`)

Connect once, then send subscribe / unsubscribe messages. Full description in README.md
("Live feed for any tickers").

**Step 1. Connect** (Postman: New → WebSocket; or `websocat`; or the browser console):
```
ws://localhost:8000/ws/stream?exchange=kalshi
```
First message: `{"type": "welcome", "exchange": "kalshi", "mode": "all", ...}`. Until you subscribe you receive
**every** Kalshi match (~380 messages/s). To subscribe straight away, put the tickers in the URL:
```
ws://localhost:8000/ws/stream?exchange=kalshi&tickers=KXBULFLGAME-26DEC07LUDCMV
```
`&all=false` = receive nothing until you subscribe.

From a terminal: `.venv\Scripts\python -m websockets "ws://localhost:8000/ws/stream?exchange=kalshi&tickers=TICKER"`.
JSON messages are typed **inside** that client (after it prints `Connected`), not at the PowerShell prompt.

**Step 2. Subscribe** (send this text):
```json
{"action": "subscribe", "tickers": ["KXSRBSLGAME-26DEC07RDNIMT-RDN", "KXCBAGAME-26DEC070635BEDSHAX"]}
```
For each match: `subscribed` → `snapshot` (score, clock, contracts with `yes_bid` / `yes_ask`) → live messages.
Add `"history": true, "history_limit": 50` to get the last 50 price changes per contract first.

**Step 3. Read the live messages**

| `type` | Main fields | Compare with Kalshi |
|---|---|---|
| `odds` | `contracts[].ticker`, `yes_bid`, `yes_ask`, `back_size`, `delay_ms`, `payload` (OddsPapi's own data) | YES button = `yes_ask`, NO button = 100 − `yes_bid` |
| `scores` | `score.home`, `score.away`, `scores` (per period) | score |
| `clocks` | `clock.currentPeriod`, `clock.currentTime` | `2ND - 62'` |
| `fixtures` | `status` (live, finished, ...) | LIVE / final |
| `bookmakers` | `exchange.suspended`, `exchange.staleOdds` | trading paused |
| `heartbeat` | every 25 s with nothing else to send | |

**Step 4. Change what you follow** (same connection):
```json
{"action": "unsubscribe", "tickers": ["KXSRBSLGAME-26DEC07RDNIMT-RDN"]}
{"action": "list"}
```

**Check the server side:** `curl http://localhost:8000/ws/stream/status`, and `curl http://localhost:8000/health`
(`runtime`: open tasks, WebSocket clients, upstream connections and cache sizes; they fall back to their idle
values when clients leave).

Tested 2026-12-07 on a live Saudi Pro League match (`KXSAUDIPLGAME-26DEC07ABHAKH`): snapshot, 192 odds updates in
60 s (median delay 146 ms), clock updates, `list`, `unsubscribe`.

---

## Typical flow

```bash
curl -X POST "http://localhost:8000/admin/sync-fixtures"                 # 1. load matches into our DB
curl -X POST "http://localhost:8000/admin/activate-markets"              # 2. activate matches starting within 24 h
curl "http://localhost:8000/fixtures?lifecycle=ACTIVE"                   # 3. see what is tradable, with exchange ids
curl "http://localhost:8000/exchanges/kalshi/fixtures/FIXTURE_ID/odds"   # 4. current prices and order book
```
