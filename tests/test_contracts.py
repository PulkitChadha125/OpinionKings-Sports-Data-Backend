"""/contracts REST, /ws/contract WebSocket and the /oddspapi catalogue (OddsPapi mocked)."""

import asyncio
import time

import httpx
import pytest

from app.services import contracts as svc
from app.services.master_contract import _market_cache

BASE = "https://v5.oddspapi.io/en"
FID = "id1000021072083178"
EV = "KXSRBSLGAME-26DEC07RDNIMT"


def _outcome(outcome_id: int, code: str, back: float, lay: float, active: bool = True) -> dict:
    return {"bookmaker": "kalshi", "outcomeId": outcome_id, "playerId": 0, "marketId": 101, "active": active,
            "price": round(1 / back, 3), "bookmakerMarketId": EV, "bookmakerOutcomeId": f"{EV}-{code}:yes",
            "changedAt": 1796650000000,
            "meta": {"back": [{"price": round(1 / back, 3), "cents": back, "size": 100}],
                     "lay": [{"price": round(1 / lay, 3), "cents": lay, "size": 50}]}}


ODDS = {
    "fixtureId": FID, "status": {"live": True, "statusId": 1, "statusName": "Live"},
    "sport": {"sportId": 10, "sportName": "Soccer"},
    "tournament": {"tournamentId": 210, "tournamentName": "Superliga", "categoryName": "Serbia"},
    "participants": {"participant1Name": "FK Radnicki Nis", "participant2Name": "FK IMT Novi Beograd"},
    "startTime": 1796644800, "clock": {"currentPeriod": "p2", "currentTime": "51:00", "stopped": False},
    "scores": {"result": {"participant1Score": 2, "participant2Score": 0},
               "p1": {"participant1Score": 1, "participant2Score": 0}},
    "bookmakers": {"kalshi": {"bookmakerFixtureId": EV, "fixturePath": "https://kalshi.com/x", "hasOdds": True}},
    "odds": {"kalshi": {f"{FID}:kalshi:101:0": _outcome(101, "RDN", 0.95, 0.07),
                        f"{FID}:kalshi:102:0": _outcome(102, "TIE", 0.06, 0.96),
                        f"{FID}:kalshi:103:0": _outcome(103, "IMT", 0.02, 0.99, active=False)}},
}
MARKETS = [{"marketId": 101, "marketName": "Full Time Result", "marketType": "1x2", "handicap": 0.0,
            "outcomes": [{"outcomeId": 101, "outcomeName": "1"}, {"outcomeId": 102, "outcomeName": "X"},
                         {"outcomeId": 103, "outcomeName": "2"}]}]


@pytest.fixture(autouse=True)
def _fresh_caches():
    svc.clear_caches()  # ticker->fixture and odds-snapshot caches are module-level
    yield
    svc.clear_caches()


def _mock_vendor(respx_mock):
    _market_cache.clear()
    respx_mock.get(f"{BASE}/fixtures/mapping").mock(return_value=httpx.Response(
        200, json=[{"bookmaker": "kalshi", "fixtureId": FID, "bookmakerFixtureId": EV}]))
    respx_mock.get(f"{BASE}/fixtures/odds").mock(return_value=httpx.Response(200, json=ODDS))
    respx_mock.get(f"{BASE}/markets").mock(return_value=httpx.Response(200, json=MARKETS))


# --- pure helpers -------------------------------------------------------------------

def test_ticker_candidates_strip_side_and_outcome():
    c = svc._ticker_candidates(f"{EV.lower()}-rdn:yes", "kalshi")
    assert EV in c and f"{EV}-RDN" in c


def test_contract_view_yes_bid_ask():
    row = svc.contract_view(f"{FID}:kalshi:101:0", _outcome(101, "RDN", 0.95, 0.07), {101: {"marketName": "FTR"}})
    assert row["ticker"] == f"{EV}-RDN" and row["side"] == "yes"
    assert row["yes_ask"] == 0.95 and row["yes_bid"] == 0.93 and row["market_name"] == "FTR"


def test_matches_by_market_and_event_ticker():
    o = _outcome(101, "RDN", 0.95, 0.07)
    assert svc.matches("x", o, None, [f"{EV}-RDN"]) and svc.matches("x", o, None, [EV.lower()])
    assert not svc.matches("x", o, None, [f"{EV}-TIE"])
    assert svc.matches("x", o, {"x"}, None) and svc.matches("x", o, None, None)


def test_validate_odds_ids():
    svc.validate_odds_ids([f"{FID}:kalshi:101:0"], FID, "kalshi")
    try:
        svc.validate_odds_ids([f"{FID}:polymarket:101:0"], FID, "kalshi")
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


# --- REST ------------------------------------------------------------------------------

def test_snapshot_by_ticker(respx_mock, app_client):
    _mock_vendor(respx_mock)
    r = app_client.get(f"/contracts/{EV}", params={"ticker": f"{EV}-RDN"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["fixture"]["fixture_id"] == FID and d["fixture"]["score"] == {"home": 2, "away": 0}
    assert d["fixture"]["exchange_fixture_id"] == EV
    assert [c["ticker"] for c in d["contracts"]] == [f"{EV}-RDN"]
    assert d["contracts"][0]["outcome_name"] == "1"

    d = app_client.get(f"/contracts/{FID}", params={"active_only": "true"}).json()
    assert {c["ticker"] for c in d["contracts"]} == {f"{EV}-RDN", f"{EV}-TIE"}


def test_snapshot_errors(respx_mock, app_client):
    _mock_vendor(respx_mock)
    respx_mock.get(f"{BASE}/fixtures/mapping").mock(return_value=httpx.Response(
        200, json=[{"bookmaker": "kalshi", "fixtureId": None, "bookmakerFixtureId": "NOPE"}]))
    assert app_client.get("/contracts/NOPE").status_code == 404
    assert app_client.get(f"/contracts/{FID}", params={"odds_ids": "bad"}).status_code == 422
    assert app_client.get(f"/contracts/{FID}/history").status_code == 422
    assert app_client.get(f"/contracts/{FID}?exchange=notanexchange").status_code == 422


def test_history_flattened_with_limit(respx_mock, app_client):
    _mock_vendor(respx_mock)
    oid = f"{FID}:kalshi:101:0"
    rows = {str(t): {"price": p, "active": True, "changedAt": t, "limit": 5}
            for t, p in ((1796650000000, 1.1), (1796650001000, 1.2), (1796650002000, 1.25))}
    hist = respx_mock.get(f"{BASE}/fixtures/odds/historical").mock(return_value=httpx.Response(
        200, json={"odds": {"kalshi": {oid: rows}}}))
    respx_mock.get(f"{BASE}/fixtures/odds/clv").mock(return_value=httpx.Response(200, json={"odds": {"kalshi": {
        oid: {"olv": {"price": 2.0, "changedAt": 1796600000000}, "clv": {"price": 1.25, "changedAt": 1796650002000}}}}}))
    r = app_client.get(f"/contracts/{EV}/history", params={"ticker": f"{EV}-RDN", "limit": 2})
    assert r.status_code == 200, r.text
    c = r.json()["contracts"][0]
    assert c["history_total"] == 3 and [h["price"] for h in c["history"]] == [1.2, 1.25]
    assert c["opening"]["implied_probability"] == 0.5 and c["ticker"] == f"{EV}-RDN"
    params = hist.calls.last.request.url.params
    assert params["bookmaker"] == "kalshi" and params["oddsIds"] == oid


# --- /oddspapi catalogue ------------------------------------------------------------------

def test_catalog_forwards_vendor_param_names(respx_mock, app_client):
    route = respx_mock.get(f"{BASE}/fixtures/odds").mock(return_value=httpx.Response(200, json={"ok": 1}))
    r = app_client.get("/oddspapi/fixtures/odds", params={"fixtureId": FID, "bookmakers": "kalshi", "mainLine": "true"})
    assert r.status_code == 200 and r.json() == {"ok": 1}
    req = route.calls.last.request
    assert req.url.params["fixtureId"] == FID and req.url.params["mainLine"] == "true"
    assert req.headers["X-API-Key"] == "test-odds-key"
    assert app_client.get("/oddspapi/fixtures/odds").status_code == 422  # fixtureId required


def test_catalog_media_redirect_and_vendor_error(respx_mock, app_client):
    respx_mock.get(f"{BASE}/media/bookmakers/pinnacle").mock(
        return_value=httpx.Response(302, headers={"location": "https://cdn.example/p.webp"}))
    r = app_client.get("/oddspapi/media/bookmakers/pinnacle", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "https://cdn.example/p.webp"
    respx_mock.get(f"{BASE}/futures/odds").mock(return_value=httpx.Response(403, json={"code": "channel_not_allowed"}))
    r = app_client.get("/oddspapi/futures/odds", params={"futureId": "id1"})
    assert r.status_code == 403 and r.json() == {"code": "channel_not_allowed"}


# --- /ws/contract -------------------------------------------------------------------------

class FakeStream:
    """Stands in for the OddsPapi WebSocket: publishes one odds update for every contract, repeatedly."""

    def __init__(self, url, api_key, channels, tracker, hub, filters=None, **kw):
        self.hub, self.filters = hub, filters or {}

    async def run(self):
        fid = self.filters["fixtureIds"][0]
        while True:
            self.hub.publish(f"fixture:{fid}", {"type": "odds", "fixtureId": fid, "ts": time.time() * 1000,
                                                "payload": {"fixtureId": fid, "odds": ODDS["odds"]}})
            self.hub.publish(f"fixture:{fid}", {"type": "clocks", "fixtureId": fid, "ts": time.time() * 1000,
                                                "payload": {"fixtureId": fid, "clock": {"currentTime": "52:00"}}})
            await asyncio.sleep(0.05)

    def status(self):
        return {"connected": True}


def test_ws_contract_snapshot_then_filtered_live(respx_mock, app_client):
    _mock_vendor(respx_mock)
    manager = app_client.app.state.ctx.contract_streams
    manager._factory = FakeStream
    with app_client.websocket_connect(f"/ws/contract?fixture={EV}&ticker={EV}-RDN") as ws:
        sub = ws.receive_json()
        assert sub["type"] == "subscribed" and sub["fixtureId"] == FID
        snap = ws.receive_json()
        assert snap["type"] == "snapshot" and [c["ticker"] for c in snap["contracts"]] == [f"{EV}-RDN"]
        seen = {}
        for _ in range(10):
            m = ws.receive_json()
            seen.setdefault(m["type"], m)
            if "odds" in seen and "clocks" in seen:
                break
        assert [c["ticker"] for c in seen["odds"]["contracts"]] == [f"{EV}-RDN"]  # other contracts filtered out
        assert seen["clocks"]["clock"] == {"currentTime": "52:00"}
        assert app_client.get("/ws/contract/status").json()["upstreams"][f"{FID}|kalshi"]["subscribers"] == 1
    for _ in range(50):  # upstream closes once the last client leaves
        if not app_client.get("/ws/contract/status").json()["upstreams"]:
            break
        time.sleep(0.05)
    assert app_client.get("/ws/contract/status").json()["upstreams"] == {}


def test_ws_contract_bad_input(app_client):
    with app_client.websocket_connect("/ws/contract?exchange=nope&fixture=id1") as ws:
        m = ws.receive_json()
        assert m["type"] == "error" and "Unknown exchange" in m["message"]
    with app_client.websocket_connect("/ws/contract") as ws:
        assert ws.receive_json()["type"] == "error"


# --- /ws/stream (subscribe to tickers by message) -------------------------------------------------------

class FakeExchangeStream:
    """Stands in for the whole-exchange OddsPapi WebSocket: updates for our match and for another one."""

    def __init__(self, url, api_key, channels, tracker, hub, filters=None, **kw):
        self.hub, self.filters = hub, filters or {}

    async def run(self):
        assert self.filters == {"bookmakers": ["kalshi"]}  # no sport / fixture filter: the whole exchange
        while True:
            now = time.time() * 1000
            self.hub.publish(f"fixture:{FID}", {"type": "odds", "fixtureId": FID, "ts": now,
                                                "payload": {"fixtureId": FID, "odds": ODDS["odds"]}})
            self.hub.publish("fixture:idOTHER", {"type": "odds", "fixtureId": "idOTHER", "ts": now,
                                                 "payload": {"fixtureId": "idOTHER", "odds": {"kalshi": {
                                                     "idOTHER:kalshi:101:0": {**_outcome(101, "XYZ", 0.5, 0.5),
                                                                              "bookmakerOutcomeId": "KXOTHER-XYZ:yes"}}}}})
            self.hub.publish(f"fixture:{FID}", {"type": "clocks", "fixtureId": FID, "ts": now,
                                                "payload": {"fixtureId": FID, "clock": {"currentTime": "60:00"}}})
            await asyncio.sleep(0.05)

    def status(self):
        return {"connected": True}


def _until(ws, wanted: str, limit: int = 40) -> dict:
    for _ in range(limit):
        m = ws.receive_json()
        if m["type"] == wanted:
            return m
    raise AssertionError(f"no {wanted} message")


def test_ws_stream_subscribe_filter_unsubscribe(respx_mock, app_client):
    _mock_vendor(respx_mock)
    mgr = app_client.app.state.ctx.ticker_streams
    mgr._factory, mgr.idle_close_sec = FakeExchangeStream, 0.05
    with app_client.websocket_connect("/ws/stream?all=false") as ws:
        assert ws.receive_json()["mode"] == "idle"
        ws.send_json({"action": "subscribe", "tickers": [f"{EV}-rdn"]})
        sub = _until(ws, "subscribed")
        assert sub["fixtureId"] == FID and sub["tickers"] == [f"{EV}-RDN"] and sub["event_ticker"] == EV
        snap = _until(ws, "snapshot")
        assert [c["ticker"] for c in snap["contracts"]] == [f"{EV}-RDN"]
        odds = _until(ws, "odds")
        assert odds["fixtureId"] == FID  # the other match is never sent
        assert [c["ticker"] for c in odds["contracts"]] == [f"{EV}-RDN"]
        assert list(odds["payload"]["odds"]["kalshi"]) == [f"{FID}:kalshi:101:0"]  # raw OddsPapi entry, cut down
        assert _until(ws, "clocks")["payload"]["clock"] == {"currentTime": "60:00"}

        ws.send_json({"action": "subscribe", "tickers": [f"{EV}-TIE"]})
        assert _until(ws, "subscribed")["match_tickers"] == [f"{EV}-RDN", f"{EV}-TIE"]
        st = app_client.get("/ws/stream/status").json()["exchanges"]["kalshi"]
        assert st["clients"] == 1 and st["fixtures_followed"] == 1 and st["tickers_followed"] == 2

        ws.send_json({"action": "unsubscribe", "tickers": [f"{EV}-RDN", f"{EV}-TIE", "NOPE"]})
        un = _until(ws, "unsubscribed")
        assert un["remaining"] == 0 and un["not_subscribed"] == ["NOPE"]
        ws.send_json({"action": "list"})
        assert _until(ws, "subscriptions")["matches"] == []
        ws.send_json({"action": "dance"})
        assert _until(ws, "error")["message"].startswith("Send JSON")
    for _ in range(60):  # the shared upstream closes once idle
        if not app_client.get("/ws/stream/status").json()["exchanges"]:
            break
        time.sleep(0.05)
    assert app_client.get("/ws/stream/status").json()["exchanges"] == {}


def test_ws_stream_sends_everything_until_subscribed(respx_mock, app_client):
    _mock_vendor(respx_mock)
    mgr = app_client.app.state.ctx.ticker_streams
    mgr._factory, mgr.idle_close_sec = FakeExchangeStream, 0.05
    with app_client.websocket_connect("/ws/stream") as ws:
        assert ws.receive_json()["mode"] == "all"
        fixtures = set()
        for _ in range(30):  # both matches arrive, with every contract of ours
            m = ws.receive_json()
            if m["type"] == "odds":
                fixtures.add(m["fixtureId"])
                if m["fixtureId"] == FID:
                    assert len(m["contracts"]) == 3 and m["event_ticker"] is None
        assert fixtures == {FID, "idOTHER"}
        assert app_client.get("/ws/stream/status").json()["exchanges"]["kalshi"]["clients_receiving_all"] == 1

        ws.send_json({"action": "subscribe", "tickers": [f"{EV}-RDN"]})
        _until(ws, "snapshot", limit=200)
        for _ in range(30):  # now only the subscribed ticker
            m = ws.receive_json()
            if m["type"] == "odds":
                assert m["fixtureId"] == FID and [c["ticker"] for c in m["contracts"]] == [f"{EV}-RDN"]
        assert app_client.get("/ws/stream/status").json()["exchanges"]["kalshi"]["clients_receiving_all"] == 0

        ws.send_json({"action": "unsubscribe", "tickers": [f"{EV}-RDN"]})
        assert _until(ws, "unsubscribed", limit=200)["mode"] == "all"
        assert app_client.get("/ws/stream/status").json()["exchanges"]["kalshi"]["clients_receiving_all"] == 1


def test_ws_stream_bad_exchange(app_client):
    with app_client.websocket_connect("/ws/stream?exchange=nope") as ws:
        assert "Unknown exchange" in ws.receive_json()["message"]


def test_ticker_router_sends_each_match_to_its_own_clients():
    from app.services.ticker_stream import Session, _Router
    r, a, b = _Router(), Session("kalshi"), Session("kalshi")
    r.by_fixture["f1"].add(a)
    r.by_fixture["f2"].add(b)
    r.publish("fixture:f1", {"fixtureId": "f1"})
    r.publish("fixture:f3", {"fixtureId": "f3"})
    assert a.queue.qsize() == 1 and b.queue.qsize() == 0 and r.messages == 2 and r.routed == 1


def test_odds_snapshot_shared_between_concurrent_callers():
    calls = []

    class Client:
        async def fixture_odds(self, fid, bookmakers=None):
            calls.append(fid)
            await asyncio.sleep(0.05)
            return {"fixtureId": fid}

    async def run():
        c = Client()
        res = await asyncio.gather(*(svc.fixture_odds_shared(c, "f1", "kalshi") for _ in range(50)))
        again = await svc.fixture_odds_shared(c, "f1", "kalshi")  # within ODDS_CACHE_SEC
        return res, again
    res, again = asyncio.run(run())
    assert len(calls) == 1 and all(r == {"fixtureId": "f1"} for r in res) and again == {"fixtureId": "f1"}


def test_kalshi_spread_and_total_tickers_fall_back_to_game_event():
    assert svc._ticker_candidates("KXSAUDIPLSPREAD-26DEC07ABHAKH-ABH2", "kalshi")[-1] == "KXSAUDIPLGAME-26DEC07ABHAKH"
    assert svc._ticker_candidates("kxsrbsltotal-26dec07rdnimt-6", "kalshi")[-1] == "KXSRBSLGAME-26DEC07RDNIMT"
    assert "GAME" not in "".join(svc._ticker_candidates("0xabc-spread", "polymarket"))
