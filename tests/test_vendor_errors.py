"""Vendor errors reach our clients unchanged: same HTTP status, same JSON body, X-Error-Source header."""

import httpx
import pytest

BASE = "https://v5.oddspapi.io/en"
EXPIRED = {"error": 401, "message": "invalid apiKey", "code": "invalid_api_key"}  # real OddsPapi body (2026-12-10)


@pytest.mark.parametrize("path", ["/exchanges/sports", "/oddspapi/sports", "/vendors/oddspapi/sports"])
def test_expired_key_is_forwarded(respx_mock, app_client, path):
    respx_mock.get(f"{BASE}/sports").mock(return_value=httpx.Response(401, json=EXPIRED))
    r = app_client.get(path)
    assert r.status_code == 401
    assert r.json() == EXPIRED
    assert r.headers["x-error-source"] == "oddspapi"


def test_no_access_is_forwarded(respx_mock, app_client):
    body = {"error": 403, "message": "channel not allowed", "code": "channel_not_allowed"}
    respx_mock.get(f"{BASE}/fixtures/odds").mock(return_value=httpx.Response(403, json=body))
    r = app_client.get("/exchanges/kalshi/fixtures/id1/odds")
    assert (r.status_code, r.json()) == (403, body)


def test_contracts_route_forwards_error(respx_mock, app_client):
    respx_mock.get(f"{BASE}/fixtures/mapping").mock(return_value=httpx.Response(401, json=EXPIRED))
    r = app_client.get("/contracts/lookup", params={"ticker": "KXTESTGAME-26DEC10AAABBB"})
    assert (r.status_code, r.json()) == (401, EXPIRED)


def test_non_json_error_keeps_status(respx_mock, app_client):
    respx_mock.get(f"{BASE}/sports").mock(return_value=httpx.Response(502, text="<html>Bad gateway</html>"))
    r = app_client.get("/exchanges/sports")
    assert r.status_code == 502
    assert r.json() == {"error": 502, "message": "<html>Bad gateway</html>", "code": "upstream_error"}
    assert r.headers["x-error-source"] == "oddspapi"


def test_no_response_is_504(respx_mock, app_client):
    respx_mock.get(f"{BASE}/sports").mock(side_effect=httpx.ConnectError("boom"))
    r = app_client.get("/exchanges/sports")
    assert r.status_code == 504
    assert r.json()["code"] == "upstream_unreachable"
    assert r.headers["x-error-source"] == "oddspapi"


def test_our_own_errors_unchanged(app_client):
    r = app_client.get("/fixtures/nope")
    assert r.status_code == 404 and "x-error-source" not in r.headers


def test_ws_contract_error_carries_vendor_body(respx_mock, app_client):
    respx_mock.get(f"{BASE}/fixtures/mapping").mock(return_value=httpx.Response(401, json=EXPIRED))
    with app_client.websocket_connect("/ws/contract?fixture=KXTESTGAME-26DEC10AAABBB&exchange=kalshi") as ws:
        msg = ws.receive_json()
    assert msg["type"] == "error"
    assert (msg["source"], msg["status"], msg["upstream"]) == ("oddspapi", 401, EXPIRED)
