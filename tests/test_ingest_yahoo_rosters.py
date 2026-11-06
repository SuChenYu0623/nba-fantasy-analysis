import pytest

from ingest.yahoo_rosters import (
    CatalogPlayer,
    RosterRow,
    RosterSyncError,
    YahooRow,
    load_aliases,
    match_players,
    normalize_name,
    to_rows,
)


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


def yrow(name, pid="y1", team="T", slot="BN", positions="PG"):
    return YahooRow(team, pid, name, positions, slot)


def cat(pid, name, active=True):
    return CatalogPlayer(pid, name, active)


def test_match_exact_after_normalization():
    out = match_players([yrow("Alperen Şengün"), yrow("Jaren Jackson Jr.", "y2")],
                        [cat("1", "Alperen Sengun"), cat("2", "Jaren Jackson Jr.")], {})
    assert [(r.player_id, r.name) for r in out] == [("1", "Alperen Şengün"), ("2", "Jaren Jackson Jr.")]
    assert out[0] == RosterRow("T", "1", "Alperen Şengün", "PG", "BN")


def test_match_alias_wins_over_name():
    out = match_players([yrow("Nic Claxton", "y9")], [cat("5", "Nicolas Claxton")], {"y9": "5"})
    assert out[0].player_id == "5"


def test_match_prefers_current_roster_when_names_collide():
    out = match_players([yrow("Jalen Johnson")], [cat("1", "Jalen Johnson", False), cat("2", "Jalen Johnson", True)], {})
    assert out[0].player_id == "2"


def test_match_collects_all_unmatched_and_raises():
    with pytest.raises(RosterSyncError) as exc:
        match_players([yrow("Nobody One", "y1"), yrow("Jalen Johnson", "y2"), yrow("Nobody Two", "y3", team="U")],
                      [cat("1", "Jalen Johnson", True), cat("2", "Jalen Johnson", True)], {})
    text = str(exc.value)
    assert "T: Nobody One (yahoo y1)" in text and "T: Jalen Johnson (yahoo y2)" in text and "U: Nobody Two (yahoo y3)" in text


def test_load_aliases(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("yahoo_player_id,player_id,note\n6153,4066636,Nic/Nicolas\n")
    assert load_aliases(p) == {"6153": "4066636"}
    assert load_aliases(tmp_path / "missing.csv") == {}
