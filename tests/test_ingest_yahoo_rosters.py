import pytest

from ingest.yahoo_rosters import RosterSyncError, normalize_name, to_rows


def yahoo_team(name, players):
    return {"teamId": "1", "teamName": name, "players": players}


def yahoo_player(slot, name, pid="100", pos=("PG", "SG")):
    return {"slot": slot, "name": name, "playerId": pid, "nbaTeam": "PHI",
            "eligiblePos": list(pos), "injury": None, "injuryCode": None, "lastGame": None}


EMPTY = {"slot": "BN", "name": "(Empty)", "playerId": None, "nbaTeam": None,
         "eligiblePos": [], "injury": None, "injuryCode": None, "lastGame": None}


def test_to_rows_skips_empty_and_maps_slots():
    rows = to_rows([yahoo_team("T", [yahoo_player("IL+", "A", "1"), yahoo_player("UTIL", "B", "2"), EMPTY])])
    assert [(r.slot, r.name, r.positions) for r in rows] == [("IL", "A", "PG,SG"), ("Util", "B", "PG,SG")]
    assert rows[0].team == "T" and rows[0].yahoo_player_id == "1"


def test_to_rows_rejects_unknown_slot():
    with pytest.raises(RosterSyncError, match="slot"):
        to_rows([yahoo_team("T", [yahoo_player("NA", "A")])])


@pytest.mark.parametrize("raw, expected", [
    ("Alperen Şengün", "alperen sengun"),
    ("Luka Dončić", "luka doncic"),
    ("Jaren Jackson Jr.", "jaren jackson jr"),
    ("Shai Gilgeous-Alexander", "shai gilgeousalexander"),
    ("  Nic   Claxton ", "nic claxton"),
])
def test_normalize_name(raw, expected):
    assert normalize_name(raw) == expected
