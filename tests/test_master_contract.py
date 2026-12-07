import asyncio
import csv

from app.services import master_contract as mc

PAYLOAD = {
    "fixtureId": "id1", "status": {"statusId": 0, "statusName": "Pre-game"},
    "sport": {"sportId": 10, "sportName": "Soccer"},
    "tournament": {"tournamentId": 8, "tournamentName": "LaLiga", "categoryName": "Spain"},
    "season": {"seasonName": "26/27"}, "startTime": 1795000000,
    "participants": {"participant1Name": "Home FC", "participant2Name": "Away FC"},
    "bookmakers": {"kalshi": {"bookmakerFixtureId": "KX-1", "fixturePath": "https://k", "hasOdds": True,
                              "staleOdds": False, "suspended": False}},
    "odds": {
        "kalshi": {"id1:kalshi:1010:0": {
            "outcomeId": 1010, "playerId": 0, "price": 2.0, "active": True, "marketId": 1010,
            "bookmakerMarketId": "KX-T", "bookmakerOutcomeId": "KX-T:yes", "changedAt": 1795000000000,
            "meta": {"back": [{"price": 2.0, "cents": 0.5, "size": 10}], "lay": [], "bookmakerLayOutcomeId": "KX-T:no"},
        }},
        "polymarket": {"id1:polymarket:1010:0": {"outcomeId": 1010, "price": 2.1}},
    },
}
CATALOGUE = {1010: {"marketType": "totals", "marketName": "Over Under", "period": "fulltime",
                    "handicap": 2.5, "playerProp": False, "outcomeName": "Over"}}


def test_contract_rows_flattens_and_filters_exchange():
    rows = mc._contract_rows(PAYLOAD, {"kalshi"}, CATALOGUE, "now")
    assert len(rows) == 1
    r = rows[0]
    assert r["odds_id"] == "id1:kalshi:1010:0" and r["home"] == "Home FC"
    assert r["bookmaker_fixture_id"] == "KX-1" and r["bookmaker_lay_outcome_id"] == "KX-T:no"
    assert r["market_name"] == "Over Under" and r["outcome_name"] == "Over" and r["handicap"] == 2.5
    assert r["implied_probability"] == 0.5 and r["best_back_size"] == 10 and r["best_lay_price"] is None


class FakeClient:
    async def fixtures(self, **kw):
        return [{"fixtureId": "id1", "status": {"statusId": 0}, "bookmakers": {"kalshi": {"hasOdds": True}}},
                {"fixtureId": "id2", "status": {"statusId": 2}, "bookmakers": {"kalshi": {"hasOdds": True}}},
                {"fixtureId": "id3", "status": {"statusId": 0}, "bookmakers": {"kalshi": {"hasOdds": False}}}]

    async def markets(self, sport_id):
        return [{"marketId": 1010, "marketName": "Over Under", "outcomes": [{"outcomeId": 1010, "outcomeName": "Over"}]}]

    async def fixture_odds(self, fixture_id, bookmakers=None):
        assert fixture_id == "id1"  # finished and no-odds fixtures are skipped
        return PAYLOAD


def test_build_keeps_rows_outside_scope(tmp_path):
    path = tmp_path / "MasterContract.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=mc.COLUMNS)
        w.writeheader()
        w.writerow({"odds_id": "old-poly", "exchange": "polymarket", "sport_id": "10"})
        w.writerow({"odds_id": "old-kalshi", "exchange": "kalshi", "sport_id": "10"})
    mc._market_cache.clear()
    res = asyncio.run(mc.build_master_contract(FakeClient(), path, ["kalshi"], [10]))
    ids = {r["odds_id"] for r in csv.DictReader(path.open(encoding="utf-8"))}
    assert ids == {"old-poly", "id1:kalshi:1010:0"}
    assert res["contracts_written_this_run"] == 1 and res["rows_kept_from_previous_file"] == 1


def _write_mc(path, n=6):
    import csv as _csv
    from app.services.master_contract import COLUMNS
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = _csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        for i in range(n):
            ex, status = [("kalshi", "Live"), ("kalshi", "Not started"), ("polymarket", "Live")][i % 3]
            w.writerow({c: "" for c in COLUMNS} | {
                "odds_id": f"id{i}:{ex}:101:0", "exchange": ex, "fixture_id": f"id{i}", "sport_id": "10",
                "status_name": status, "home": "FK Radnicki Nis" if i == 0 else 'Club "Quoted", FC', "away": "IMT",
                "tournament_name": "Superliga", "category_name": "Serbia", "market_type": "1x2",
                "bookmaker_fixture_id": f"KXEV-{i}", "bookmaker_market_id": f"KXEV-{i}",
                "bookmaker_outcome_id": f"KXEV-{i}-RDN:yes", "active": "True", "handicap": "0.0",
                "best_back_cents": "0.42", "back_levels": '[{"cents": 0.42, "size": 10}]'})


def test_master_contract_json_cursor_pages_filters_and_types(tmp_path):
    from app.services.master_contract import query_master_contract
    path = tmp_path / "MasterContract.csv"
    _write_mc(path, n=7)
    seen, cursor = [], None
    while True:  # every row exactly once, in file order
        page = query_master_contract(path, limit=3, cursor=cursor)
        seen += [r["odds_id"] for r in page["rows"]]
        cursor = page["next_cursor"]
        assert page["has_more"] == (cursor is not None)
        if not cursor:
            break
    assert seen == [f"id{i}:{['kalshi', 'kalshi', 'polymarket'][i % 3]}:101:0" for i in range(7)]

    first = query_master_contract(path, exchange="kalshi", limit=4, include_total=True)
    assert first["matched_total"] == 5 and first["returned"] == 4 and first["has_more"]
    last = query_master_contract(path, exchange="kalshi", limit=4, cursor=first["next_cursor"])
    assert last["returned"] == 1 and last["next_cursor"] is None
    assert query_master_contract(path, status="live", include_total=True)["matched_total"] == 5
    assert query_master_contract(path, ticker="kxev-0-rdn")["returned"] == 1
    assert query_master_contract(path, search="radnicki")["returned"] == 1
    row = query_master_contract(path, limit=1)["rows"][0]
    assert row["sport_id"] == 10 and row["active"] is True and row["best_back_cents"] == 0.42
    assert row["back_levels"] == [{"cents": 0.42, "size": 10}] and row["price"] is None
    assert query_master_contract(path, limit=2)["rows"][1]["home"] == 'Club "Quoted", FC'


def test_master_contract_json_cursor_errors(tmp_path):
    import os
    import pytest as _pytest
    from app.services.master_contract import CursorError, query_master_contract
    path = tmp_path / "MasterContract.csv"
    _write_mc(path)
    cur = query_master_contract(path, limit=2)["next_cursor"]
    with _pytest.raises(CursorError) as e:
        query_master_contract(path, limit=2, cursor="not-a-cursor")
    assert not e.value.stale
    with _pytest.raises(CursorError) as e:  # filters must stay the same
        query_master_contract(path, limit=2, cursor=cur, exchange="kalshi")
    assert not e.value.stale
    _write_mc(path, n=9)  # file rebuilt between pages
    os.utime(path, ns=(1, 1))
    with _pytest.raises(CursorError) as e:
        query_master_contract(path, limit=2, cursor=cur)
    assert e.value.stale
