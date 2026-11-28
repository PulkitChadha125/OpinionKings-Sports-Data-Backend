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
