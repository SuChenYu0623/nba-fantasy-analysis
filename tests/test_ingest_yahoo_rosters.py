import json
from datetime import datetime

import pytest

from ingest.yahoo_rosters import (
    CatalogPlayer,
    RosterRow,
    RosterSyncError,
    YahooRow,
    load_aliases,
    match_players,
    normalize_name,
    render_csv,
    to_rows,
    validate_csv,
    write_and_commit,
)
from tests.support import git, repo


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


def test_to_rows_rejects_missing_player_id_on_non_empty_row():
    ghost = {**yahoo_player("BN", "Ghost"), "playerId": None}
    with pytest.raises(RosterSyncError) as exc:
        to_rows([yahoo_team("T", [ghost])])
    first, detail = str(exc.value).splitlines()
    assert "playerId" in first and detail == "T: Ghost"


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


def rrow(team, pid, name="P", pos="SF,PF", slot="BN"):
    return RosterRow(team, pid, name, pos, slot)


def test_render_csv_quotes_only_commas():
    text = render_csv([rrow("IU 信徒", "1", "Alperen Şengün", "PF,C", "C"), rrow("T", "2", "B", "C", "IL")])
    assert text == 'team,player_id,name,yahoo_positions,slot\nIU 信徒,1,Alperen Şengün,"PF,C",C\nT,2,B,C,IL\n'


def league_files(tmp_path, teams):
    (tmp_path / "league.json").write_text(json.dumps({"my_team": teams[0]}, ensure_ascii=False))
    sched = "season,week,team_a,team_b\n" + "".join(f"2027,1,{a},{b}\n" for a, b in zip(teams[::2], teams[1::2]))
    (tmp_path / "schedule.csv").write_text(sched)
    return tmp_path / "league.json", tmp_path / "schedule.csv"


TEAMS = [f"T{i}" for i in range(12)]


def twelve():
    return [rrow(t, str(i)) for i, t in enumerate(TEAMS)]


def test_validate_passes_for_well_formed_csv(tmp_path):
    validate_csv(render_csv(twelve()), *league_files(tmp_path, TEAMS), set(map(str, range(12))))


def test_validate_rejects_duplicate_player(tmp_path):
    rows = twelve() + [rrow("T0", "1")]
    with pytest.raises(RosterSyncError, match="duplicates"):
        validate_csv(render_csv(rows), *league_files(tmp_path, TEAMS), set(map(str, range(12))))


def test_validate_rejects_partial_page(tmp_path):
    with pytest.raises(RosterSyncError, match="12 teams"):
        validate_csv(render_csv(twelve()[:7]), *league_files(tmp_path, TEAMS), set(map(str, range(12))))


def test_validate_rejects_team_missing_from_schedule(tmp_path):
    rows = twelve()[:-1] + [rrow("Renamed", "11")]
    league, sched = league_files(tmp_path, TEAMS)
    with pytest.raises(RosterSyncError) as exc:
        validate_csv(render_csv(rows), league, sched, set(map(str, range(12))))
    assert "Renamed" in str(exc.value)


NOW = datetime(2026, 11, 6, 13, 30)
NEW = "team,player_id,name,yahoo_positions,slot\nT,2,B,PG,BN\n"


def test_unchanged_content_is_not_committed(tmp_path):
    root = repo(tmp_path)
    assert write_and_commit(root, (root / "league" / "rosters.csv").read_text(), NOW) == "unchanged"
    assert git(root, "rev-list", "--count", "HEAD").strip() == "1"


def test_changed_content_commits_only_rosters(tmp_path):
    root = repo(tmp_path)
    (root / "other.txt").write_text("dirty")
    assert write_and_commit(root, NEW, NOW) == "committed"
    assert git(root, "log", "-1", "--format=%s").strip() == "chore: update rosters.csv (2026-11-06 13:30)"
    assert git(root, "show", "--name-only", "--format=", "HEAD").split() == ["league/rosters.csv"]
    assert git(root, "status", "--porcelain").strip() == "M other.txt"


def test_staged_files_block_commit_but_file_is_written(tmp_path):
    root = repo(tmp_path)
    (root / "other.txt").write_text("staged")
    git(root, "add", "other.txt")
    assert write_and_commit(root, NEW, NOW) == "written_not_committed"
    assert (root / "league" / "rosters.csv").read_text() == NEW
    assert git(root, "rev-list", "--count", "HEAD").strip() == "1"


def test_manual_edits_are_overwritten(tmp_path):
    root = repo(tmp_path)
    (root / "league" / "rosters.csv").write_text("manual")
    assert write_and_commit(root, NEW, NOW) == "committed"
    assert (root / "league" / "rosters.csv").read_bytes() == NEW.encode()


def test_hand_edit_restored_to_head_is_unchanged(tmp_path):
    root = repo(tmp_path)
    head_text = (root / "league" / "rosters.csv").read_text()
    (root / "league" / "rosters.csv").write_text("manual")
    assert write_and_commit(root, head_text, NOW) == "unchanged"
    assert (root / "league" / "rosters.csv").read_text() == head_text
    assert git(root, "rev-list", "--count", "HEAD").strip() == "1"


def test_remaining_ms_clamps_to_step_default_and_budget(monkeypatch):
    from ingest import yahoo_rosters

    monkeypatch.setattr(yahoo_rosters.time, "monotonic", lambda: 100.0)
    # 預算還很多：用步驟預設值
    assert yahoo_rosters._remaining_ms(200.0, 30_000) == 30_000
    # 只剩 5 秒：壓到剩餘預算
    assert yahoo_rosters._remaining_ms(105.0, 30_000) == 5_000
    # 預算用完：最小 1 ms（Playwright 的 0 代表不限時）
    assert yahoo_rosters._remaining_ms(90.0, 30_000) == 1
