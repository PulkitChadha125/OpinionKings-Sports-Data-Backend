"""/contracts REST, /ws/contract WebSocket and the /oddspapi catalogue (OddsPapi mocked)."""

import asyncio
import time

import httpx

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
    assert r.status_code == 502 and r.json()["detail"]["status"] == 403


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
