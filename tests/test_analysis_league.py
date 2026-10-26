import json

import pandas as pd
import pytest

from analysis.league import ROSTER_COLUMNS, LeagueError, load_league, read_league, write_roster
from tests.support import truncate_projection

HEADER = "team,player_id,name,yahoo_positions,slot\n"
KNOWN = {f"{t}{i}" for t in range(12) for i in range(3)}


def rows(teams: int = 12) -> str:
    out = []
    for t in range(teams):
        out.append(f"T{t},{t}0,Player {t}0,PG,PG")
        out.append(f"T{t},{t}1,Player {t}1,C,BN")
        out.append(f"T{t},{t}2,Player {t}2,SF,IL")
    return "\n".join(out) + "\n"


def write(tmp_path, body: str, my_team: str = "T0"):
    rosters, league = tmp_path / "rosters.csv", tmp_path / "league.json"
    rosters.write_text(HEADER + body)
    league.write_text(json.dumps({"my_team": my_team}, ensure_ascii=False))
    return rosters, league


def test_loads_league_and_active_excludes_il(tmp_path):
    league = load_league(*write(tmp_path, rows()), KNOWN)
    assert league.my_team == "T0"
    assert list(league.rosters.columns) == ["team", "player_id", "name", "yahoo_positions", "slot"]
    active = league.active()
    assert len(active) == 12 and active["T0"] == ["00", "01"]


def test_reports_every_problem(tmp_path):
    body = rows(11) + "T11,999,Ghost,PG,PG\nT11,00,Dup,PG,BN\nT11,111,,PG,Bench\n"
    with pytest.raises(LeagueError) as exc:
        load_league(*write(tmp_path, body), KNOWN | {"111"})
    msg = str(exc.value)
    for expected in ("line 35: unknown player_id 999", "line 36: player_id 00 duplicates line 2",
                     "line 37: name is required", "line 37: slot must be one of"):
        assert expected in msg


def test_team_count_must_be_twelve(tmp_path):
    with pytest.raises(LeagueError, match="expected 12 teams, got 11"):
        load_league(*write(tmp_path, rows(11)), KNOWN)


def test_my_team_must_exist(tmp_path):
    with pytest.raises(LeagueError, match="my_team 'T0 ' is not a team"):
        load_league(*write(tmp_path, rows(), my_team="T0 "), KNOWN)


def test_missing_columns_and_invalid_league_json(tmp_path):
    rosters, league = write(tmp_path, rows())
    rosters.write_text("team,player_id\n")
    with pytest.raises(LeagueError, match="missing columns"):
        load_league(rosters, league, KNOWN)
    rosters, league = write(tmp_path, rows())
    league.write_text("{}")
    with pytest.raises(LeagueError, match="league.json is invalid"):
        load_league(rosters, league, KNOWN)


def test_utf8_bom_is_accepted(tmp_path):
    rosters, league = write(tmp_path, rows())
    rosters.write_bytes(b"\xef\xbb\xbf" + (HEADER + rows()).encode("utf-8"))
    assert load_league(rosters, league, KNOWN).my_team == "T0"


def test_empty_and_non_utf8_csv_raise_league_error(tmp_path):
    rosters, league = write(tmp_path, rows())
    rosters.write_text("")
    with pytest.raises(LeagueError, match="is empty"):
        load_league(rosters, league, KNOWN)
    rosters.write_bytes((HEADER + "T0,00,\u738b,PG,PG\n").encode("cp950"))
    with pytest.raises(LeagueError, match="UTF-8"):
        load_league(rosters, league, KNOWN)


def test_my_team_must_be_a_string(tmp_path):
    rosters, league = write(tmp_path, rows())
    for bad in ('{"my_team": 3}', '{"my_team": ""}', '{"my_team": null}'):
        league.write_text(bad)
        with pytest.raises(LeagueError, match="my_team must be a string"):
            load_league(rosters, league, KNOWN)


def test_active_keeps_team_with_only_il_players(tmp_path):
    body = rows(11) + "T11,110,Player 110,PG,IL\nT11,111,Player 111,C,IL\n"
    active = load_league(*write(tmp_path, body), KNOWN).active()
    assert len(active) == 12 and active["T11"] == [] and list(active)[:2] == ["T0", "T1"]


def test_write_roster_replaces_whole_table(conn, tmp_path):
    truncate_projection(conn)
    write_roster(conn, load_league(*write(tmp_path, rows()), KNOWN))
    body = rows().replace("T0,02,Player 02,SF,IL\n", "").replace("T1,11,Player 11,C,BN", "T1,11,Player 11,C,IL")
    write_roster(conn, load_league(*write(tmp_path, body, my_team="T1"), KNOWN))
    db = conn.execute("SELECT team, player_id, name, yahoo_positions, slot, is_mine, roster_order FROM league.roster ORDER BY roster_order").fetchall()
    assert len(db) == 35 and "02" not in {r[1] for r in db}
    assert db[:4] == [("T0", "00", "Player 00", "PG", "PG", False, 1), ("T0", "01", "Player 01", "C", "BN", False, 2),
                      ("T1", "10", "Player 10", "PG", "PG", True, 3), ("T1", "11", "Player 11", "C", "IL", True, 4)]
    assert {r[0] for r in db if r[5]} == {"T1"} and [r[6] for r in db] == list(range(1, 36))
    assert conn.execute("SELECT count(DISTINCT updated_at) FROM league.roster").fetchone() == (1,)


def test_read_league_from_roster_table(conn, tmp_path):
    truncate_projection(conn)
    with pytest.raises(LeagueError, match="league.roster is empty"):
        read_league(conn)
    league = load_league(*write(tmp_path, rows(), my_team="T3"), KNOWN)
    write_roster(conn, league)
    back = read_league(conn)
    assert back.my_team == "T3" and list(back.rosters.columns) == ROSTER_COLUMNS
    pd.testing.assert_frame_equal(back.rosters, league.rosters)
    assert back.active() == league.active()


def test_read_league_without_my_team_raises(conn, tmp_path):
    truncate_projection(conn)
    write_roster(conn, load_league(*write(tmp_path, rows()), KNOWN))
    conn.execute("UPDATE league.roster SET is_mine = false")
    with pytest.raises(LeagueError, match="league.roster has no team marked is_mine"):
        read_league(conn)
