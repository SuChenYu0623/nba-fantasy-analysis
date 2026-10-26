import json
import subprocess
from pathlib import Path
from datetime import date, timedelta

import pandas as pd
import pytest

from analysis import moves
from analysis.categories import CATEGORIES
from analysis.league import LeagueError
from analysis.projection import PROJECTION_COLUMNS
from analysis.store import INSEASON_COLUMNS, write_projection, write_snapshot, write_values
from analysis.valuation import VALUE_COLUMNS
from tests.support import truncate_projection

TAU2 = dict.fromkeys(CATEGORIES, 1.0)
TEAMS = [f"T{i:02d}" for i in range(12)]
ROSTERED = [f"p{i:02d}" for i in range(12)]
IDS = ROSTERED + ["f1", "f2"]
PARAMS = {"valuation": {"method": "g"}, "moves": {"variance_scale": 2.0}}


def proj_rows(ids) -> pd.DataFrame:
    rows = []
    for i, pid in enumerate(ids):
        row = dict.fromkeys(PROJECTION_COLUMNS, 1.0)
        row |= {"player_id": pid, "position": "G", "adjusted": False, "pts": 10.0 + i, "games": 82.0,
                "fga": 10.0, "fgm": 5.0, "fta": 4.0, "ftm": 3.0, "tpa": 4.0, "tpm": 1.5}
        rows.append(row)
    return pd.DataFrame(rows)[PROJECTION_COLUMNS]


def values(ids) -> pd.DataFrame:
    return pd.DataFrame([{c: 1.0 for c in VALUE_COLUMNS} | {"player_id": p, "rank": i + 1, "method": "g", "dollars": 30.0 - i,
                                                            "per_game_total": 1.0, "per_game_rank": i + 1}
                         for i, p in enumerate(ids)])


def count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM projection.{table}").fetchone()[0]


def roster_count(conn) -> int:
    return conn.execute("SELECT count(*) FROM league.roster").fetchone()[0]


@pytest.fixture
def env(conn, tmp_path, monkeypatch):
    truncate_projection(conn)
    players = pd.DataFrame({"player_id": IDS + ["ghost"], "display_name": IDS + ["Ghost"], "current_team_id": "1",
                            "position": "G", "on_current_roster": True})
    weeks = pd.DataFrame({"season": [2027] * 4, "week_num": [1, 2, 3, 4],
                          "start_date": [date(2026, 10, 19) + timedelta(days=7 * i) for i in range(4)],
                          "end_date": [date(2026, 10, 25) + timedelta(days=7 * i) for i in range(4)]})
    monkeypatch.setattr(moves.wh, "load_players", lambda c: players)
    monkeypatch.setattr(moves.wh, "load_fantasy_weeks", lambda c: weeks)
    monkeypatch.setattr(moves.wh, "load_week_counts", lambda c: {2027: 20})
    monkeypatch.setattr(moves.wh, "load_player_weeks", lambda c: pd.DataFrame({"season": []}))
    monkeypatch.setattr(moves.wh, "load_played", lambda c, season, before: set())
    monkeypatch.setattr(moves, "weekly_variance", lambda window: TAU2)
    monkeypatch.setattr(moves, "rosters_dirty", lambda rosters_path, league_path: False)
    rows = [{"team": t, "player_id": p, "name": p, "yahoo_positions": "PG", "slot": "PG"} for t, p in zip(TEAMS, ROSTERED)]
    rows.append({"team": "T01", "player_id": "ghost", "name": "Ghost", "yahoo_positions": "PG", "slot": "BN"})
    rosters, league, params = tmp_path / "rosters.csv", tmp_path / "league.json", tmp_path / "params.json"
    pd.DataFrame(rows).to_csv(rosters, index=False)
    league.write_text(json.dumps({"my_team": "T00"}))
    params.write_text(json.dumps(PARAMS))
    write_projection(conn, 2027, proj_rows(IDS), "h")
    write_values(conn, 2027, values(IDS), "h")
    return conn, params, rosters, league


def test_run_writes_a_set_per_team(env):
    conn, params, rosters, league = env
    result = moves.run(conn, 2027, params, rosters, league)
    m = result.moves
    assert result.written and result.runs == 12 and m.state.me == "T00"
    assert len(m.waiver) > 0 and len(m.near_even) > 0
    assert result.message.startswith("wrote moves for 12 teams for season 2027 from A 季前預測（2027 季）: T00 E = ")
    rows = conn.execute("SELECT id, team, my_team, source, as_of, variance_scale, expected_wins, category_rates, "
                        "rosters_dirty, run_at FROM projection.moves_run ORDER BY id").fetchall()
    assert [r[1] for r in rows] == TEAMS
    assert {r[2:6] for r in rows} == {("T00", "A 季前預測（2027 季）", None, 2.0)}
    assert {r[8] for r in rows} == {False} and len({r[9] for r in rows}) == 1
    by_team = {r[1]: r for r in rows}
    run_id, mine_e, rates = by_team["T00"][0], by_team["T00"][6], by_team["T00"][7]
    assert mine_e == pytest.approx(m.expected_wins) and rates.keys() == set(CATEGORIES)
    assert by_team["T11"][6] > mine_e  # 視角換成 pts 最高的 T11
    waiver = conn.execute("SELECT rank, add_id FROM projection.moves_waiver WHERE run_id = %s ORDER BY rank", (run_id,)).fetchall()
    assert waiver == list(enumerate(m.waiver["add"], start=1))
    kinds = dict(conn.execute("SELECT kind, count(*) FROM projection.moves_trade WHERE run_id = %s GROUP BY kind",
                              (run_id,)).fetchall())
    assert "main" not in kinds
    assert kinds.get("win_win", 0) == len(m.win_win) and kinds.get("near_even", 0) == len(m.near_even)
    assert conn.execute("SELECT count(*) FROM projection.moves_trade WHERE opp_delta IS NULL").fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM projection.moves_trade t JOIN projection.moves_run r ON r.id = t.run_id "
                        "WHERE t.team = r.team").fetchone() == (0,)  # 不會跟自己交易
    assert count(conn, "moves_missing") == 12
    assert conn.execute("SELECT DISTINCT player_id, team FROM projection.moves_missing").fetchall() == [("ghost", "T01")]
    assert roster_count(conn) == 13


def test_runs_coexist_and_record_rosters_dirty(env, monkeypatch):
    conn, params, rosters, league = env
    moves.run(conn, 2027, params, rosters, league)
    monkeypatch.setattr(moves, "rosters_dirty", lambda rosters_path, league_path: True)
    moves.run(conn, 2027, params, rosters, league)
    assert conn.execute("SELECT rosters_dirty, count(*), count(DISTINCT run_at) FROM projection.moves_run "
                        "GROUP BY rosters_dirty ORDER BY rosters_dirty").fetchall() == [(False, 12, 1), (True, 12, 1)]
    assert roster_count(conn) == 13


def test_run_records_snapshot_as_of(env):
    conn, params, rosters, league = env
    write_snapshot(conn, 2027, date(2026, 11, 3), proj_rows(IDS).assign(games_played=0)[INSEASON_COLUMNS], values(IDS), "h")
    result = moves.run(conn, 2027, params, rosters, league)
    assert result.moves.state.source == "B 季中快照 2026-11-03"
    assert conn.execute("SELECT DISTINCT as_of, source FROM projection.moves_run").fetchall() == [
        (date(2026, 11, 3), "B 季中快照 2026-11-03")]


def test_run_rewrites_league_roster(env):
    conn, params, rosters, league = env
    moves.run(conn, 2027, params, rosters, league)
    df = pd.read_csv(rosters, dtype=str)
    df = df[df["player_id"] != "ghost"]
    df.loc[df["player_id"] == "p00", "slot"] = "BN"
    df.to_csv(rosters, index=False)
    moves.run(conn, 2027, params, rosters, league)
    rows = conn.execute("SELECT team, player_id, slot, is_mine, roster_order, updated_at FROM league.roster ORDER BY roster_order").fetchall()
    assert [(r[0], r[1], r[4]) for r in rows] == [(t, p, i) for i, (t, p) in enumerate(zip(TEAMS, ROSTERED), start=1)]
    assert rows[0][2] == "BN" and [r[3] for r in rows] == [True] + [False] * 11
    latest = conn.execute("SELECT max(run_at) FROM projection.moves_run").fetchone()[0]
    assert {r[5] for r in rows} == {latest}


def test_failed_run_keeps_previous_roster_and_runs(env, monkeypatch):
    conn, params, rosters, league = env
    moves.run(conn, 2027, params, rosters, league)
    df = pd.read_csv(rosters, dtype=str)
    df[df["player_id"] != "ghost"].to_csv(rosters, index=False)
    original, calls = moves.write_moves, []

    def flaky(c, season, m, my_team):
        calls.append(m.state.me)
        if len(calls) == 5:
            raise RuntimeError("boom")
        return original(c, season, m, my_team)

    monkeypatch.setattr(moves, "write_moves", flaky)
    with pytest.raises(RuntimeError, match="boom"):
        moves.run(conn, 2027, params, rosters, league)
    assert count(conn, "moves_run") == 12 and roster_count(conn) == 13
    assert conn.execute("SELECT count(*) FROM league.roster WHERE player_id = 'ghost'").fetchone() == (1,)


def test_run_covers_team_with_only_il_players(env):
    conn, params, rosters, league = env
    df = pd.read_csv(rosters, dtype=str)
    df.loc[df["player_id"] == "p05", "slot"] = "IL"
    df.to_csv(rosters, index=False)
    result = moves.run(conn, 2027, params, rosters, league)
    assert result.runs == 12
    run_id = conn.execute("SELECT id FROM projection.moves_run WHERE team = 'T05'").fetchone()[0]
    assert conn.execute("SELECT count(*) FROM projection.moves_trade WHERE run_id = %s", (run_id,)).fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM projection.moves_waiver WHERE run_id = %s", (run_id,)).fetchone() == (0,)


def test_run_loads_state_once_and_searches_trades_per_team(env, monkeypatch):
    conn, params, rosters, league = env
    calls = {"state": 0, "pool": []}
    load, pool = moves.load_state, moves._trade_pool

    def counting_load(*args):
        calls["state"] += 1
        return load(*args)

    monkeypatch.setattr(moves, "load_state", counting_load)
    monkeypatch.setattr(moves, "_trade_pool", lambda state: calls["pool"].append(state.me) or pool(state))
    moves.run(conn, 2027, params, rosters, league)
    assert calls["state"] == 1 and calls["pool"] == TEAMS


def test_run_skips_without_league_files_or_moves_block(env):
    conn, params, rosters, league = env
    r = moves.run(conn, 2027, params, rosters.parent / "nope.csv", league)
    assert not r.written and r.moves is None and r.message == f"skipped: {rosters.parent / 'nope.csv'} not found"
    r = moves.run(conn, 2027, params, rosters, league.parent / "nope.json")
    assert not r.written and r.message == f"skipped: {league.parent / 'nope.json'} not found"
    params.write_text(json.dumps({"valuation": {"method": "g"}}))
    r = moves.run(conn, 2027, params, rosters, league)
    assert not r.written and r.message == "skipped: params.json has no moves block; run nba-analysis backtest-moves"
    assert count(conn, "moves_run") == 0 and roster_count(conn) == 0


def test_run_skips_season_without_projection(env):
    conn, params, rosters, league = env
    truncate_projection(conn)
    r = moves.run(conn, 2027, params, rosters, league)
    assert not r.written and r.message.startswith("skipped: ") and "nba-analysis project --season 2027" in r.message
    assert count(conn, "moves_run") == 0 and roster_count(conn) == 0


def test_run_raises_on_invalid_inputs(env):
    conn, params, rosters, league = env
    df = pd.read_csv(rosters, dtype=str)
    df[df["team"] != "T11"].to_csv(rosters, index=False)
    with pytest.raises(LeagueError, match="expected 12 teams, got 11"):
        moves.run(conn, 2027, params, rosters, league)
    with pytest.raises(FileNotFoundError, match="nba-analysis backtest"):
        moves.run(conn, 2027, params.parent / "missing.json", rosters, league)
    assert count(conn, "moves_run") == 0 and roster_count(conn) == 0


def test_load_moves_params(tmp_path):
    path = tmp_path / "params.json"
    with pytest.raises(FileNotFoundError, match="nba-analysis backtest"):
        moves.load_moves_params(path)
    path.write_text('{"valuation": {"method": "g"}}')
    assert moves.load_moves_params(path) == ("g", None)
    path.write_text('{"valuation": {"method": "z"}, "moves": {"variance_scale": 3}}')
    assert moves.load_moves_params(path) == ("z", 3.0)
    for bad in ("0", "-1.5", "NaN", "Infinity"):
        path.write_text('{"valuation": {"method": "g"}, "moves": {"variance_scale": %s}}' % bad)
        with pytest.raises(ValueError, match="moves.variance_scale must be a positive number"):
            moves.load_moves_params(path)
    for bad in ('{"valuation": {"method": "g"}, "moves": {"report": "x"}}', '{"moves": {"variance_scale": 3}}', "{"):
        path.write_text(bad)
        with pytest.raises(ValueError, match="params.json is invalid"):
            moves.load_moves_params(path)


def test_rosters_dirty_is_false_when_git_is_missing(monkeypatch, tmp_path):
    def no_git(*a, **kw):
        raise FileNotFoundError("git")

    monkeypatch.setattr(moves.subprocess, "run", no_git)
    assert moves.rosters_dirty(tmp_path / "rosters.csv", tmp_path / "league.json") is False


def test_rosters_dirty_detects_uncommitted_change(tmp_path):
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q"], cwd=tmp_path, check=True)
    folder = tmp_path / "league"
    folder.mkdir()
    rosters, league = folder / "rosters.csv", folder / "league.json"
    rosters.write_text("a\n")
    league.write_text("{}")
    subprocess.run([*git, "add", "."], cwd=tmp_path, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "x"], cwd=tmp_path, check=True)
    assert moves.rosters_dirty(rosters, league) is False
    rosters.write_text("b\n")
    assert moves.rosters_dirty(rosters, league) is True


def test_rosters_dirty_accepts_relative_paths(tmp_path, monkeypatch):
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "league").mkdir()
    (tmp_path / "league" / "rosters.csv").write_text("a\n")
    (tmp_path / "league" / "league.json").write_text("{}")
    subprocess.run([*git, "add", "."], cwd=tmp_path, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "x"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    rosters, league = Path("league/rosters.csv"), Path("league/league.json")
    assert moves.rosters_dirty(rosters, league) is False
    rosters.write_text("b\n")
    assert moves.rosters_dirty(rosters, league) is True


def test_load_moves_params_reads_matchup_block(tmp_path):
    path = tmp_path / "params.json"
    path.write_text('{"valuation": {"method": "g"}, "moves": {"variance_scale": 3}}')
    assert moves.load_moves_params(path, "matchup") == ("g", None)
    path.write_text('{"valuation": {"method": "g"}, "matchup": {"variance_scale": 2.5}}')
    assert moves.load_moves_params(path, "matchup") == ("g", 2.5)
    path.write_text('{"valuation": {"method": "g"}, "matchup": {"variance_scale": 0}}')
    with pytest.raises(ValueError, match="matchup.variance_scale must be a positive number"):
        moves.load_moves_params(path, "matchup")
