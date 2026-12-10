# CLAUDE.md: project handoff and progress log

Read this first in every new session. It records what has been done, what was verified against the real vendor
APIs, what is still broken, and what to do next. **Update the progress log at the end of every session.**
User-facing docs live in `README.md`.

## Project in one paragraph
FastAPI backend for **OpinionKings** (prediction-market product). Two vendors:
1. **OddsPapi** (v5, B2B trial): fixtures, scores, odds with order-book depth, and each exchange's own id for a match
   on Kalshi / Polymarket / Polymarket US / ProphetX / Limitless. REST + WebSocket.
2. **SportsDataIO**: scores, box scores, lineups, injuries. **No key yet.**
Our backend stores fixtures (SQLite), runs a market lifecycle (SCHEDULED → ACTIVE 24 h before start → LIVE → FINISHED),
and pushes live updates to the frontend over `/ws/live`. Purpose right now: November proof of concept plus vendor evaluation
(latency/reliability numbers in `/metrics/latency`).

## How to run / check things
- Run: `run project.bat` → http://localhost:8000/docs. Restart after any `.env` change (`--reload` ignores `.env`).
- Run in Docker: `docker compose up -d --build` → http://localhost:8002/docs (`docker compose logs -f`, `docker compose down`).
- Unit tests: `.venv\Scripts\python -m pytest -q` (53 tests, vendors mocked; all pass as of 2026-12-10).
- One contract live vs Kalshi: `python -m scripts.contract_watch --fixture <Kalshi event ticker> [--ticker ...] [--history]`
  against a running server (background jobs not needed).
- WebSocket continuity: `python -m scripts.ws_monitor --seconds 600 --every 30` (vendor side) and
  `python -m scripts.live_client` against a server running with `BACKGROUND_JOBS_ENABLED=true` (frontend side).
- Live vendor check: `.venv\Scripts\python -m scripts.test_apis [--skip-ws] [--ws-seconds 30]`.
- Regenerate docs: `python -m scripts.export_openapi` (→ `docs/openapi.json`),
  `python -m scripts.export_endpoints_csv` (→ `docs/api_endpoints.csv`; calls real APIs and **runs
  `POST /admin/sync-fixtures` once**).
- Vendor docs: https://docs.oddspapi.io/llms-full.txt (whole OddsPapi doc set as one text file; grep it).

## Conventions
- Secrets only in `.env` (gitignored). Never commit keys, never hard-code them.
- Swagger sections are defined in `app/api/tags.py`. Order: OddsPapi → SportsDataIO → Backend. New endpoints must use
  one of those tag constants.
- After changing endpoints: re-run `export_openapi` and `export_endpoints_csv`, and update README.

## Current state (2026-12-07, end of session 4b)

| Item | State |
|---|---|
| `ODDSPAPI_API_KEY` | Set in `.env`. Trial started 2026-11-17 (nominal end ~12-01) but **still worked on 2026-12-07**. Expect 401/403 any day |
| `SPORTSDATAIO_API_KEY` | **Missing**. All `/stats/*` and `/vendors/sportsdataio/*` return 503 |
| `BACKGROUND_JOBS_ENABLED` | `false` (user wanted on-demand only). `true` also starts the WebSocket |
| OddsPapi REST | Verified with live data: sports, bookmakers, tournaments, fixtures, live/today, odds, mapping |
| OddsPapi WebSocket | Continuous as of 2026-11-28 (10 min soak, 0 disconnects); headroom is thin (see issue 1) |
| Cricket | OddsPapi `sportId = 27` (64 fixtures on exchanges). Not in `SPORT_IDS` yet |
| Lifecycle | Verified live: SCHEDULED → ACTIVE and → FINISHED transitions happen |
| `/contracts/*` (REST) | Verified by the user against the Kalshi UI (score, clock, YES = `yes_ask`, NO = 100 - `yes_bid`) |
| `WS /ws/stream` | Verified by the user live (Kalshi). All-data mode when nothing is subscribed. Polymarket untested |
| MasterContract | CSV build + `/json` with cursor pagination verified on the full 127 MB file |
| Docs | README, usage.md, Swagger (dark theme), `docs/openapi.json`, `docs/api_endpoints.csv` all current |
| Stress / leaks | Clean as of 2026-12-07 (see session 4b) |
| Git | Pushed to personal `main` + company `oddspapi-integration` (Claude commits only when the user asks) |
| VPS | Commit 2f24148 deployed 2026-12-10. Live since 2026-12-09: Docker container `ok-sports-backend`, public `http://186.242.213.54:8002` (open). See `linux setup.md` |

## Progress log

### 2026-11-17: session 1 (OddsPapi key, first live verification, docs)
Done:
- Added the OddsPapi key to `.env`. Ran `scripts.test_apis` against the real API.
- **Fixed `normalize.parse_oddspapi_fixture`**: v5 nests fields (`sport.sportId`, `participants.participant1Name`,
  `status.statusId`, `tournament.*`). Before the fix every fixture was "TBD vs TBD" with `statusId=None`, so the
  lifecycle never saw live/finished/cancelled. It now reads nested fields with a flat fallback (the WebSocket and tests may use flat).
- **WebSocket login filters**: added `Settings.ws_filters` (`sportIds` = `SPORT_IDS`, `bookmakers` = `EXCHANGES`), passed
  in `app/main.py` and `scripts/test_apis.py`. Before this we subscribed to every bookmaker and sport.
- `scripts/test_apis.py`: `/fixtures/live` and `/fixtures/today` need `sportId` (they returned 400 without it); now passes `sport_id=10`.
- Swagger regrouped into vendor sections (`app/api/tags.py`); description in `app/main.py` rewritten in three parts.
- New `scripts/export_endpoints_csv.py` → `docs/api_endpoints.csv` (every endpoint, params, curl, real response).
- README restructured: Vendor 1 OddsPapi / Vendor 2 SportsDataIO / Backend.
- `zstandard` was pip-installed into `.venv` for an experiment. **Not** in `requirements.txt`, not used by the app.

Verified facts (live):
- `/fixtures` per sport on our 5 exchanges: soccer 973, basketball 1068, cricket 64.
- Fixture payload `bookmakers.<slug>` already contains `bookmakerFixtureId` (e.g. Kalshi
  `KXINTLFRIENDLYGAME-26NOV17KSAUZB`), `fixturePath`, `hasOdds`, `staleOdds`, `suspended`.
- Odds payload: `odds.<bookmaker>.<fixtureId:bookmaker:outcomeId:playerId>` → `price`, `limit`, `meta.back[]/lay[]`
  (`price`, `cents`, `size`, `limit`), `bookmakerMarketId`, `bookmakerOutcomeId`, `betslip`, `changedAt`.
- WS `login_ok` echoes the accepted filters and `resume.resumeWindowMs = 60000`.
- REST latency from here: about 170–500 ms for most calls, about 1 s for big fixture lists.

### 2026-11-28: session 2 (review only, no code changes)
- Re-checked the project: 19/19 tests pass; server boots; `/health`, `/exchanges/sports`,
  `/exchanges/kalshi/fixtures?sport_id=10` return live data (~1 s). OddsPapi trial ends ~2026-12-01.
- **MasterContract.csv**: `POST /exchanges/master-contract` (`app/services/master_contract.py`) builds one row
  per contract (odds id) with fixture, exchange-native ids, market names (from `/markets`, cached per sport),
  price, best back/lay, order book. `GET` downloads it. Full run verified: 2,741 fixtures, 272k rows, 250 MB,
  5.7 min, 0 errors. No bulk odds endpoint exists (`/fixtures/odds/main` = main lines only), so it is
  1 odds call per fixture.
- **Memory-leak fixes**: `LatencyTracker._pending` was an unbounded list (only drained by a background job,
  which is off) → bounded deque. `LiveHub.latest` kept one odds snapshot per fixture forever → LRU cap
  2000, and dropped on FINISHED/CANCELLED. `/vendors/*` passthrough created one latency key per distinct
  path → keyed by first segment. WS `snapshot_required` resync task was unreferenced and could overlap
  → one tracked task. MasterContract build streams to disk (memory flat at ~140 MB across 5 builds).
- **WebSocket re-tested** (new `scripts/ws_monitor.py`, `scripts/live_client.py`): same filters as before,
  ~1,700 msg/s, ~3.5 MB/s JSON. 10 min: 1.03 M messages, 0 disconnects, longest silence 0.8 s. Full backend
  (jobs on) + `/ws/live` client 3 min: 296k odds delivered, longest silence 0.8 s, ws:odds delay flat.
  No 4002 this time, but delay p95 spiked to ~2 s once (min 6-7) = consumer briefly behind. Local clock is
  ~150 ms behind OddsPapi, so delays read negative; watch for a rising trend, not the absolute value.
- Tests: 25 (added `test_master_contract.py`, `test_memory_bounds.py`). Async tests use `asyncio.run`
  (no pytest-asyncio installed).

### 2026-12-01: session 3 (review + test plan, no code changes)
- 25/25 tests pass. Server boots; `/health`, `/exchanges/sports`, `/exchanges/kalshi/fixtures?sport_id=10`,
  `/fixtures` return 200 with live data (0.2–1 s). `/stats/*` still 503 (no SportsDataIO key).
- OddsPapi key still worked on 2026-12-01, which is the expected trial end date. Expect 401/403 soon.
- `master_contract.build_master_contract` now logs one INFO line at the end with the time taken, rows and errors
  (the user wanted the duration visible in the server log, not only in the `duration_sec` response field).

### 2026-12-07: session 4 (MasterContract refresh, Kalshi matching, full OddsPapi API in our backend)
- OddsPapi key still works (trial nominally ended ~12-01). MasterContract.csv rebuilt: 127,332 contracts,
  2,283 fixtures, 118 MB, 5 min 17 s, 0 errors.
- **Kalshi cross-check (verified live, needs the user's VPN; Kalshi is blocked from their network):**
  OddsPapi `bookmakers.kalshi.bookmakerFixtureId` = Kalshi event ticker; `bookmakerOutcomeId` minus `:yes` = Kalshi
  market ticker; best back `cents` = Kalshi `yes_ask_dollars`; best lay `cents` = `no_ask` = 1 - `yes_bid`. Prices
  matched exactly or within 1¢ (fetch timing). Scores matched Kalshi `/live_data` exactly. Kalshi milestone
  `source_ids.source_2_id` = OddsPapi `externalProviders.opticoddsId`; Kalshi basketball `genius_fixture_id` =
  OddsPapi `betgeniusId`. Kalshi now returns prices only as `*_dollars` strings.
- **New (user wants to use only our backend, never OddsPapi directly):**
  - `/oddspapi/*`: all 32 OddsPapi REST endpoints mirrored one-to-one (`app/api/oddspapi_catalog.py`), vendor
    parameter names via aliases, media endpoints return a redirect.
  - `/contracts/*` (`app/api/contracts.py`, `app/services/contracts.py`): lookup by Kalshi ticker (reverse mapping
    via `/fixtures/mapping?bookmakerFixtureIds=`), live snapshot with `yes_bid`/`yes_ask`, score, history
    (flattened `/fixtures/odds/historical` + `/clv`).
  - `WS /ws/contract` (`app/api/live.py`, `app/services/contract_stream.py`): one OddsPapi WebSocket per
    (fixture, exchange) with `fixtureIds` + `bookmakers` login filters, shared by clients, closed when the last
    leaves, capped by `CONTRACT_WS_MAX_UPSTREAMS` (5; OddsPapi allows 8 WS per key). Order: subscribe upstream,
    then REST snapshot, optional history, then live. Channels: fixtures, scores, clocks, odds, bookmakers.
  - `scripts/contract_watch.py` terminal client. `Exchange` enum gained `4casters`, `overtime.io`.
  - `export_endpoints_csv` now skips POST/GET master-contract (it used to run a full rebuild) and has examples
    for every new endpoint.
- **Vendor facts found:** history rows have price/limit/active only (no depth, so no historical bid); "clv" is the
  price at kick-off, not the latest; a live contract has 10k-17k history rows (~2.5 MB). Not on our trial key
  (403 `channel_not_allowed`): parlay, sgp, futures odds/clv/historical. `fixtures/settlement` 502 from OddsPapi,
  `futures/settlement` 422, `periods` 404. `/fixtures` drops finished matches, so past matches can't be listed:
  keep them in our DB. Spread/total Kalshi event tickers don't reverse-map (fixed later: we fall back to the `GAME` ticker).
- Live test: `/ws/contract` odds arrive 150-250 ms after OddsPapi's `ts`, clocks ~150 ms.

### 2026-12-07 (later): session 4b (/ws/stream, dark Swagger, Kalshi REST check)
- REST check vs the Kalshi UI passed on Radnicki Nis v IMT (KXSRBSLGAME-26DEC07RDNIMT): score, period and clock
  matched; RDN YES = `yes_ask`, NO = 100 - `yes_bid`. Worked example added to README. Kalshi's big "%" is last-trade
  based and not available from OddsPapi (no trades). OddsPapi sometimes omits a near-0 contract (IMT at 1c) from
  live odds; it is still in history. After full time `/contracts` returns `Finished` + no contracts and
  `history?ticker=` fails ("No contract matches"); `history?odds_ids=` works. Not fixed yet.
- **OddsPapi WS capacity (measured):** no per-connection fixture limit is documented; limits are 8 connections per
  key, 4002 backpressure, login-only filters (changing them = reconnect). One connection with `bookmakers=[kalshi]`
  and no sport filter: ~600 fixtures, ~320 msg/s, ~0.7 MB/s, 0 disconnects in 70 s.
- **New `WS /ws/stream`** (`app/services/ticker_stream.py`, `app/api/live.py`): message-based subscribe /
  unsubscribe / list / ping, tickers from any matches on one client connection, max 500 tickers per client. One
  shared OddsPapi WS per exchange (whole exchange), routed by fixtureId to subscribers; opens on first client,
  closes 30 s after the last. Live messages = our shaped fields + `payload` (OddsPapi payload cut to the client's
  tickers). Optional history on subscribe. `GET /ws/stream/status`. Live test: median 146 ms odds delay.
  Only Kalshi tested; Polymarket works the same way (`?exchange=polymarket`) but is unverified.
- Swagger `/docs` is now a dark themed page (`app/api/docs_theme.py`; `docs_url=None` in `FastAPI(...)`).
- Tests: 41.
- **Stress test** (scratchpad `stress.py`, server with background jobs on): per cycle 3,000 local REST calls
  (conc. 60, ~115 rps, all 200), 24 vendor REST calls, 100 `/ws/stream` clients (incl. 20 leaving mid-subscribe,
  20 unsubscribing), 20 `/ws/contract`, 30 `/ws/live`. Found and fixed: (1) every subscribe made its own OddsPapi
  REST calls -> 429s; now ticker->fixture is LRU-cached and odds snapshots are shared in flight + 1 s cache
  (`contracts.fixture_odds_shared`); (2) the idle-close task of the shared upstream was only weakly referenced and
  got garbage-collected mid-close ("Task was destroyed but it is pending", half-closed socket); now kept in
  `TickerStreamManager._bg`; (3) a client leaving mid-subscribe could stay routed; `detach` now scans all fixtures;
  (4) spread/total Kalshi tickers failed in /ws/stream; `_ticker_candidates` now adds the GAME event. After the
  fixes: 0 errors, tasks/clients/upstreams back to idle values after every cycle, idle RSS flat (~135-155 MB; the
  rest is `LiveHub.latest`, capped at 2000). `/health` now has a `runtime` block for this.
- `GET /exchanges/master-contract/json` (`master_contract.query_master_contract`): the saved CSV as typed JSON with
  filters + **cursor pagination**. Cursor = base64 JSON {v: file mtime+size, p: byte offset of the next record,
  f: filter hash}; pages seek straight to `p` (records split on newlines outside quotes). Rebuilt file -> 409,
  bad cursor / changed filters -> 400.
- `/ws/stream` all-data mode (user request): a client with no subscriptions gets every message of the exchange
  (`_Router.everything`); first subscribe switches to its tickers, unsubscribing all switches back; `all=false`
  disables. Live: ~450 matches, ~380 msg/s. `run project.bat` uses --reload: editing code drops the user's
  WebSocket with 1012 (service restart).
- Final check (end of session 4b): every route has a Swagger section + summary, every route is in README/usage,
  `docs/openapi.json` matches the app. Stress re-run with all-data clients (10) + MasterContract JSON paging added:
  3 cycles, 9,000 local REST (all 200), 72 vendor REST (all 200), 0 client errors, 0 server errors, 0 429s; tasks back
  to 12 and WS clients/upstreams to 0 after every cycle; idle RSS ~185-200 MB, flat with jobs only (LiveHub capped). Full file: 28 pages x 5000 in ~21 s, each row once. `include_total` scans
  the whole file. Runs in a thread. Note for the user: never
  `curl -o MasterContract.csv` inside the project folder (overwrites the file being served -> broken 64 KB file).

### 2026-12-08: session 5 (VPS access setup, no code changes)
- Started hosting on the team Hostinger VPS. Full progress and next steps are in **`linux setup.md`**. Read that file
  when the user asks about the VPS/Linux setup.
- SSH key `~/.ssh/ok_vps` created with a passphrase; public key ready to send to Harshit (admin). Waiting for access.
- trading-engine `main` binds `127.0.0.1:8000` by default (`KALSHI_API_HOST` / `KALSHI_API_PORT`).

### 2026-12-09: session 6 (VPS login works, Docker image)
- VPS login works: Linux user is **`pulkeet`** (not `pulkit`), `ssh ok-vps` alias in `~/.ssh/config`. Temporary password
  changed. Server is empty: Ubuntu 26.10, **Python 3.14**, 95 GB free, 7.7 GB RAM, only ports 22 and 9090 (Hostinger web console) in use.
- Plan changed to **Docker**, one folder per app under `/opt/ok/` (`/opt/ok/ok-sports-backend` for this one).
- New `Dockerfile` (python:3.12-slim, non-root UID 1000, 1 uvicorn worker, no --reload, HEALTHCHECK on `/health`;
  skips asyncpg/pytest/respx), `docker-compose.yml` (service/container `ok-sports-backend`, `127.0.0.1:8002 -> 8000`,
  `env_file: .env`, `./data:/data` holds `sportdata.db` + `MasterContract.csv`, restart unless-stopped, log rotation),
  `.dockerignore` (.env never in the image). Verified locally: healthy, `/health`, `/docs`, `/exchanges/sports` 200,
  `/ws/stream?exchange=kalshi` 2,330 messages in 8 s. Slow home network: pip needed timeout/retries to build.
- **Deployed on the VPS and public** (details, commands and troubleshooting: local-only `linux setup.md`, not in git):
  Docker (`docker.io` + compose + buildx) and Nginx installed; code in `/opt/ok/ok-sports-backend` (uploaded with
  `git archive` + scp, because the read-only deploy key is still waiting for Harshit); public at
  `http://186.242.213.54:8002` (Nginx → `127.0.0.1:8002`, WebSocket headers, **open, no auth**: user's decision for the
  client demo). Verified from outside: `/docs`, `/health` 200, `/ws/stream` 2,494 msgs in 8 s.
- Fix: the container crash-looped on the server ("unable to open database file") because pulkeet is uid 1002 and the
  image user is 1000. `docker-compose.yml` now has `user: "${APP_UID:-1000}:${APP_GID:-1000}"`; server `.env` has
  `APP_UID=1002`, `APP_GID=1002`. README has a "Run with Docker" section.

### 2026-12-10: session 7 (vendor errors passed through unchanged)
- Auto-restart: the VPS Docker setup is enough for the user (`restart: unless-stopped`). Not checked on the server
  whether `systemctl is-enabled docker` is on (SSH key needs its passphrase); the user should check it once.
- **Vendor errors now reach the client unchanged** (user request: when the OddsPapi subscription ends the frontend must
  see OddsPapi's own error). One app-wide handler (`app/api/errors.py`, registered in `app/main.py`) replaces the ~20
  per-route `provider_http_error` 502 wrappers (removed, along with `deps.provider_http_error`). `ProviderError` now keeps
  the parsed JSON `body`. Response = vendor status + vendor JSON body + header `X-Error-Source: oddspapi|sportsdataio`;
  no response -> 504 `upstream_unreachable`; non-JSON -> vendor status + `{"error","message","code":"upstream_error"}`;
  missing key stays our 503 `{"detail"}`. WS `{"type":"error"}` messages (`/ws/contract`, `/ws/stream`) gained
  `source`/`status`/`upstream`.
- Real OddsPapi bodies (checked live): bad/expired key 401 `{"error":401,"message":"invalid apiKey","code":"invalid_api_key"}`,
  no key 401 `missing_api_key`, 422 `validation_error` with `details`. Live check with a fake key on a temporary server:
  `/exchanges/sports`, `/oddspapi/sports`, `/contracts/lookup`, `/vendors/oddspapi/sports` all return exactly that 401.
- Tests: 53 (new `tests/test_vendor_errors.py`). README has a "Vendor errors" section; usage.md, `docs/api_endpoints.csv`
  regenerated.
- Full test pass (2026-12-10): 53/53 unit tests; every endpoint against real APIs (43x 200; 403/501 are OddsPapi's own
  replies now passed through; 503 = no SportsDataIO key); admin jobs + MasterContract build/download/json on a scratch
  server (sync 2,461 seen, activate 169 in 2 min 41 s, 0 errors). Stress (scratchpad `stress.py`, jobs on, 3 cycles):
  9,000 local REST + 72 vendor REST all 200, 0 WS client errors, tasks back to 12 and connections to 0 after every cycle;
  idle RSS 188 -> 209 -> 226 MB then back to 207 MB flat with no clients (= LiveHub full at 2000, no leak). 4x WS 4002
  backpressure on the jobs-on background stream (issue 1; jobs are off on the VPS). Error path under load (fake key,
  `error_stress.py`): 600/600 REST and 60/60 WS errors exact, tasks flat. The VPS runbook confirms Docker is enabled at boot.
- Committed `2f24148` (local `main`, not pushed) and deployed to the VPS (git archive + scp). Verified public: healthy,
  `/docs` + `/exchanges/sports` 200, `/oddspapi/periods` -> OddsPapi's own 403 `channel_not_allowed` + `X-Error-Source`.

## Known issues / open problems (priority order)

1. **WebSocket 4002 backpressure** (not reproduced on 2026-11-28 in 10 min, but little headroom). Even with filters, the `odds` channel sends about 450 frames/s (about 1 MB/s JSON)
   for Polymarket/Kalshi order books. The connection drops after about 20–30 s, reconnects, and odds arrive about 10 s late.
   Options: (a) `receiveType: "zstd"` (5–6× smaller; decode each binary frame with `zstandard` dictless decompress;
   check `login_ok.receiveType` because the server may downgrade). My test script hung, so this is unverified.
   (b) Move JSON parsing/processing off the receive loop (queue + worker). (c) Narrow filters (`tournamentIds`) or drop
   `odds` from `ODDSPAPI_WS_CHANNELS` and poll REST odds only for ACTIVE fixtures.
2. **`activate_markets` is slow** (~1 s per fixture: 1 odds call + one `/fixtures/mapping` call per exchange, sequential).
   Fix: use `bookmakers.<slug>.bookmakerFixtureId` / `hasOdds` from the `/fixtures` response that `sync_fixtures` already
   fetches; skip the per-exchange mapping calls. Also saves trial quota.
3. **`scripts/test_apis.py` picks a poor sample fixture** (earliest upcoming, may have no exchange pricing). Should pick
   one where `bookmakers.<slug>.hasOdds` is true.
4. **SportsDataIO untested**: needs the key. Then run `scripts.test_apis`, inspect `samples/`, and tighten
   `parse_sportsdataio_soccer_game`. Cricket paths aren't in their public OpenAPI files, so ask the vendor.
5. Old rows in `sportdata.db` may still say "TBD" from before the normalizer fix (sync updates them over time). Deleting
   `sportdata.db` is safe; it is recreated on startup.

6. `/contracts` and `/ws/contract` only cover what OddsPapi still lists; once a match drops out of `/fixtures`,
   lookup by ticker and `/score` return 404. Settlement is not available on the trial (see session 4).

## Next steps (suggested)
**Start of next session:** read this file, then ask the user what to work on. For anything about the VPS / server /
Linux / deployment, read `linux setup.md` first (local-only file, not in git): how to log in, folders, commands, updates. User preferences: short, direct,
step-by-step answers; commands for **PowerShell** (`$env:USERPROFILE`, not `%USERPROFILE%`); REST checks before
WebSocket; JSON for the WS client is typed inside `python -m websockets`, not at the PowerShell prompt; don't edit code
while the user is testing on `run project.bat` (--reload restarts the server and drops their WebSocket).
- [ ] Test `/ws/stream?exchange=polymarket` live (only Kalshi verified).
- [ ] Issue 6: keep finished matches (ticker lookup / history?ticker= fail after full time).
- [ ] Automated score/price checker vs Kalshi (`/live_data`, `/events`) logging mismatches and lag to `reports/`.
- [ ] Fix issue 2 (fast activation from the fixtures payload).
- [ ] Fix issue 1 (zstd or processing queue), then turn `BACKGROUND_JOBS_ENABLED=true` back on.
- [ ] Add cricket: `SPORT_IDS=10,11,14,27`.
- [ ] Decide whether to add trial bookmakers `betfair-ex`, `matchbook`, `draftkings-predictions`, `4casters`, `overtime.io`
      to `EXCHANGES`. The `Exchange` enum in `app/api/exchanges.py` lacks `4casters` and `overtime.io`, and lists
      `novig.us`, `gemini`, `myriad`, `robinhood`, `crypto.com`, which are **not** on our trial.
- [ ] Get the SportsDataIO key; verify its endpoints.
- [ ] Vendor recommendation report from `/metrics/latency` + `reports/`.
- [ ] Production: Postgres + Alembic, Redis for `live_hub`, API auth, remove `/vendors/*` passthrough.
