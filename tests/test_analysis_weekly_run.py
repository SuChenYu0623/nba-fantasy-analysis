import json
import re
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import weekly
from analysis.calendar import CalendarError
from analysis.categories import CATEGORIES
from analysis.projection import PROJECTION_COLUMNS
from analysis.store import write_projection, write_values
from analysis.valuation import VALUE_COLUMNS
from tests.analysis_support import frame, game
from tests.support import truncate_projection
from tests.test_analysis_weekly_store import sample

TEAMS = [f"T{i:02d}" for i in range(12)]
ROSTERED = [f"p{i:02d}" for i in range(12)]
IDS = ROSTERED + ["f1", "f2"]
WEEK1 = [date(2026, 10, 19) + timedelta(days=i) for i in range(7)]
WEEKS = ("season,week,start,end,playoff\n2027,1,2026-10-19,2026-10-25,false\n"
         "2027,2,2026-10-26,2026-11-01,true\n")
SCHEDULE = "season,week,team_a,team_b\n" + "".join(f"2027,1,{TEAMS[2 * i]},{TEAMS[2 * i + 1]}\n" for i in range(6))
PARAMS = {"valuation": {"method": "g"}, "matchup": {"variance_scale": 2.0, "week_spread": 1.0}}
AS_OF = WEEK1[2]  # 第 1 週週三
SOURCE = "A 季前預測（2027 季）"


def proj_rows(ids) -> pd.DataFrame:
    """每場預測；自由球員 f1、f2 的計數類是名單球員的 3、4 倍（streaming 一定划算）。"""
    rows = []
    for i, pid in enumerate(ids):
        scale = {"f1": 3.0, "f2": 4.0}.get(pid, 1.0)
        row = dict.fromkeys(PROJECTION_COLUMNS, scale)
        row |= {"player_id": pid, "position": "G", "adjusted": False, "pts": 10.0 + i, "games": 82.0, "tov": 1.0,
                "fga": 10.0, "fgm": 5.0, "fta": 4.0, "ftm": 3.0, "tpa": 4.0 * scale, "tpm": 1.5 * scale}
        rows.append(row)
    return pd.DataFrame(rows)[PROJECTION_COLUMNS]


def values(ids) -> pd.DataFrame:
    return pd.DataFrame([{c: 1.0 for c in VALUE_COLUMNS} | {"player_id": p, "rank": i + 1, "method": "g",
                                                            "dollars": 30.0 - i, "per_game_total": 1.0,
                                                            "per_game_rank": i + 1}
                         for i, p in enumerate(ids)])


def count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM projection.{table}").fetchone()[0]


@pytest.fixture
def env(conn, tmp_path, monkeypatch):
    truncate_projection(conn)
    players = pd.DataFrame({"player_id": IDS + ["ghost"], "display_name": IDS + ["Ghost"], "current_team_id": "1",
                            "position": "G", "on_current_roster": True})
    days = [date(2026, 10, 19) + timedelta(days=i) for i in range(14)]
    monkeypatch.setattr(weekly.wh, "load_players", lambda c: players)
    monkeypatch.setattr(weekly.wh, "load_schedule",
                        lambda c: pd.DataFrame({"season": 2027, "game_date": days, "team_id": "1"}))
    monkeypatch.setattr(weekly.wh, "load_games", lambda c: frame(
        [game("p00", WEEK1[0], 2027, pts=30), game("p00", WEEK1[1], 2027, pts=30)]))
    monkeypatch.setattr(weekly.wh, "load_injuries", lambda c, d: pd.DataFrame(columns=["player_id", "fantasy_status", "return_date"]))
    monkeypatch.setattr(weekly.wh, "load_player_weeks", lambda c: pd.DataFrame({"season": []}))
    monkeypatch.setattr(weekly.wh, "load_played", lambda c, season, before: set())
    monkeypatch.setattr(weekly, "game_variance", lambda window: np.ones(len(CATEGORIES)))
    monkeypatch.setattr(weekly, "rosters_dirty", lambda rosters_path, league_path: False)
    rows = [{"team": t, "player_id": p, "name": p, "yahoo_positions": "PG", "slot": "PG"} for t, p in zip(TEAMS, ROSTERED)]
    rows.append({"team": "T01", "player_id": "ghost", "name": "Ghost", "yahoo_positions": "C", "slot": "BN"})
    paths = {name: tmp_path / name for name in ("params.json", "rosters.csv", "league.json", "weeks.csv",
                                               "schedule.csv", "inseason_adjustments.csv")}
    pd.DataFrame(rows).to_csv(paths["rosters.csv"], index=False)
    paths["league.json"].write_text(json.dumps({"my_team": "T00"}))
    paths["params.json"].write_text(json.dumps(PARAMS))
    paths["weeks.csv"].write_text(WEEKS)
    paths["schedule.csv"].write_text(SCHEDULE)
    write_projection(conn, 2027, proj_rows(IDS), "h")
    write_values(conn, 2027, values(IDS), "h")
    return conn, paths


def run(env, as_of=AS_OF, season=2027):
    conn, p = env
    return weekly.run(conn, season, as_of, p["params.json"], p["rosters.csv"], p["league.json"], p["weeks.csv"],
                      p["schedule.csv"], p["inseason_adjustments.csv"])


def test_run_writes_all_teams(env):
    conn, _ = env
    result = run(env)
    assert result.written and result.matchup.my_team == "T00"
    assert result.message.startswith(f"wrote matchup for season 2027 week 1 (2026-10-19 – 2026-10-25) from {SOURCE}: "
                                     "T00 vs T01 W = ")
    run_id, *row = conn.execute("SELECT id, season, week, week_start, week_end, as_of, source, my_team, variance_scale, "
                                "rosters_dirty FROM projection.matchup_run").fetchone()
    assert row == [2027, 1, WEEK1[0], WEEK1[-1], AS_OF, SOURCE, "T00", 2.0, False]
    assert conn.execute("SELECT week_spread, method, projection_as_of FROM projection.matchup_run").fetchone() == (
        1.0, "g", None)
    assert count(conn, "matchup_out") == 0
    teams = {r[0]: r[1:] for r in conn.execute("SELECT team, opponent, expected_wins, games_played, games_remaining "
                                               "FROM projection.matchup_team")}
    assert set(teams) == set(TEAMS) and teams["T01"][0] == "T00" and teams["T00"][1] is not None
    assert teams["T00"][2:] == (2, 5)  # p00 前兩天有實際數據，as_of 起還有 5 場
    w = conn.execute("SELECT win_prob_week FROM projection.matchup_team WHERE team = 'T00'").fetchone()[0]
    assert 0 < w < 1 and w == pytest.approx(result.matchup.team("T00").win_prob_week)
    assert result.message.endswith(f"T00 vs T01 W = {w:.0%}")
    assert count(conn, "matchup_category") == 12 * len(CATEGORIES)
    pts = conn.execute("SELECT actual, projected FROM projection.matchup_category WHERE team = 'T00' AND category = 'pts'").fetchone()
    assert pts == (60.0, 60.0 + 5 * 10.0)
    lineup = conn.execute("SELECT game_date, slot, recommended FROM projection.matchup_lineup WHERE team = 'T00' "
                          "ORDER BY game_date").fetchall()
    assert [r[0] for r in lineup] == WEEK1 and [r[2] for r in lineup] == [False] * 3 + [True] * 4
    assert conn.execute("SELECT count(*) FROM projection.matchup_lineup WHERE team = 'T01'").fetchone() == (14,)
    stream = conn.execute("SELECT rank, add_id, drop_id, add_games FROM projection.matchup_stream WHERE team = 'T00' "
                          "ORDER BY rank").fetchall()
    assert stream[0] == (1, "f2", "p00", 4)
    assert conn.execute("SELECT count(*) FROM league.roster").fetchone() == (13,)


def test_espn_out_all_week_free_agent_not_streamed(env, monkeypatch):
    conn, _ = env
    injury = pd.DataFrame([{"player_id": "f2", "fantasy_status": "OUT", "return_date": WEEK1[-1] + timedelta(days=1)}])
    monkeypatch.setattr(weekly.wh, "load_injuries", lambda c, d: injury)
    run(env)
    adds = {r[0] for r in conn.execute("SELECT add_id FROM projection.matchup_stream WHERE team = 'T00'")}
    assert adds and "f2" not in adds
    assert conn.execute("SELECT player_id, return_date FROM projection.matchup_out").fetchall() == [
        ("f2", WEEK1[-1] + timedelta(days=1))]


def test_unplayed_free_agent_not_streamed(env, monkeypatch):
    conn, _ = env
    asked = []
    monkeypatch.setattr(weekly.wh, "load_played",
                        lambda c, season, before: asked.append((season, before)) or set(ROSTERED) | {"f1"})
    run(env)
    adds = {r[0] for r in conn.execute("SELECT add_id FROM projection.matchup_stream WHERE team = 'T00'")}
    assert asked == [(2027, AS_OF)] and adds and "f2" not in adds


def test_preseason_preview_uses_week_one_and_recommends_every_day(env):
    conn, _ = env
    result = run(env, as_of=date(2026, 10, 10))
    assert result.written and result.matchup.week.week == 1
    assert conn.execute("SELECT sum(games_played) FROM projection.matchup_team").fetchone() == (0,)
    assert conn.execute("SELECT bool_and(recommended) FROM projection.matchup_lineup").fetchone() == (True,)


def test_playoff_week_without_matchups_only_has_lineups(env):
    conn, _ = env
    result = run(env, as_of=date(2026, 10, 26))
    assert result.written and result.message.endswith("T00 has no opponent")
    assert conn.execute("SELECT count(*), count(opponent), count(win_prob_week), count(expected_wins) "
                        "FROM projection.matchup_team").fetchone() == (12, 0, 0, 0)
    assert conn.execute("SELECT count(win_prob) FROM projection.matchup_category").fetchone() == (0,)
    assert count(conn, "matchup_stream") == 0
    assert conn.execute("SELECT count(*), bool_or(recommended) FROM projection.matchup_lineup").fetchone() == (13 * 7, False)


def test_runs_coexist(env):
    conn, _ = env
    run(env)
    run(env)
    assert count(conn, "matchup_run") == 2 and count(conn, "matchup_team") == 24


def test_run_skips(env):
    conn, p = env
    assert run(env, as_of=date(2026, 11, 1)).message == "skipped: 2026-11-02 is after the last week of season 2027"
    assert run(env, season=2028).message == "skipped: weeks.csv has no season 2028"
    params = p["params.json"]
    params.write_text(json.dumps({"valuation": {"method": "g"}}))
    assert run(env).message == "skipped: params.json has no matchup block; run nba-analysis backtest-matchup"
    params.write_text(json.dumps({"valuation": {"method": "g"}, "matchup": {"variance_scale": 2.0}}))  # 舊版區塊
    assert run(env).message == ("skipped: params.json matchup block has no week_spread; "
                                "run nba-analysis backtest-matchup")
    params.write_text(json.dumps(PARAMS))
    for name in ("weeks.csv", "schedule.csv", "rosters.csv", "league.json"):
        path = p[name]
        path.rename(path.with_suffix(".bak"))
        assert run(env).message == f"skipped: {path} not found"
        path.with_suffix(".bak").rename(path)
    truncate_projection(conn)
    r = run(env)
    assert not r.written and r.message.startswith("skipped: ") and "nba-analysis project --season 2027" in r.message
    assert count(conn, "matchup_run") == 0


@pytest.mark.parametrize("spread", [-0.5, "wide", None, float("nan")])
def test_run_rejects_invalid_week_spread(env, spread):
    conn, p = env
    p["params.json"].write_text(json.dumps({"valuation": {"method": "g"},
                                            "matchup": {"variance_scale": 2.0, "week_spread": spread}}))
    with pytest.raises(ValueError, match="params.json is invalid"):
        run(env)
    assert count(conn, "matchup_run") == 0


def test_run_raises_on_invalid_schedule(env):
    conn, p = env
    p["schedule.csv"].write_text(SCHEDULE + "2027,2,T00,Nobody\n")
    with pytest.raises(CalendarError, match="unknown team 'Nobody'"):
        run(env)
    assert count(conn, "matchup_run") == 0


def test_render_summary(env):
    result = run(env)
    names = pd.Series({"p00": "Player Zero", "f2": "Free Two"})
    text = weekly.render_summary(result.matchup, names)
    assert "第 1 週（2026-10-19 – 2026-10-25）" in text
    assert re.search(r"T00 vs T01：本週勝率 \d+%（領先 \d+ · 拉鋸 \d+ · 落後 \d+）", text)
    assert "2026-10-22 先發：" in text and "Player Zero" in text
    assert "Streaming（每週簽約上限 5 次）：" in text and "1. 簽 Free Two（剩 4 場）丟 Player Zero：本週勝率 +" in text
    assert sum(line.startswith(c) for line in text.splitlines() for c in CATEGORIES) == len(CATEGORIES)


def test_group_thresholds_include_both_ends_in_tossup():
    assert [weekly.group(p) for p in (1.0, 0.56, 0.55, 0.5, 0.45, 0.44, 0.0)] == [
        "領先", "領先", "拉鋸", "拉鋸", "拉鋸", "落後", "落後"]


def test_render_summary_counts_groups_and_shows_points():
    m = sample()
    text = weekly.render_summary(m, pd.Series({"a1": "Alpha", "f1": "Free"}))
    assert "A vs B：本週勝率 75%（領先 11 · 拉鋸 0 · 落後 0）" in text
    assert "1. 簽 Free（剩 3 場）丟 a2：本週勝率 +40.0%，改善 pts，變差 —" in text
    assert "穩贏" not in text and "ΔE" not in text
