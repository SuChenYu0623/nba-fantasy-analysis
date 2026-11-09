from datetime import date, datetime, time

import pandas as pd
import pytest

from analysis import weekly
from analysis.calendar import LeagueWeek
from analysis.categories import CATEGORIES
from analysis.league import LeagueError, load_league
from analysis.lineup import by_value
from analysis.store import write_snapshot
from analysis.swap import SwapInvalid, SwapNotFound, SwapUnavailable, swap_options, swapped_plan
from tests.analysis_support import frame, game
from tests.test_analysis_weekly_run import (AS_OF, ET, IDS, ROSTERED, WEEK1, add_score, env, proj_rows,  # noqa: F401
                                            run, values)


def stored_w(conn, team="T00") -> float:
    return conn.execute("SELECT win_prob_week FROM projection.matchup_team WHERE team = %s", (team,)).fetchone()[0]


def test_baseline_matches_stored_run(env):
    conn, _ = env
    run(env)
    result = swap_options(conn, "p00")
    assert (result.season, result.week, result.week_start, result.week_end, result.as_of) == (
        2027, 1, WEEK1[0], WEEK1[-1], AS_OF)
    assert (result.team, result.opponent, result.drop) == ("T00", "T01", "p00")
    assert result.win_prob == pytest.approx(stored_w(conn))
    assert [o.add for o in result.options] == ["f2", "f1"]


def test_option_values(env):
    conn, _ = env
    run(env)
    result = swap_options(conn, "p00")
    f2 = result.options[0]
    assert f2.add == "f2" and f2.add_games == 4 and f2.win_prob > result.win_prob
    assert len(f2.win_probs) == len(result.win_probs) == len(CATEGORIES)
    assert all(type(p) is float for p in (*f2.win_probs, *result.win_probs, f2.win_prob, f2.expected_wins))


def test_swapped_plan_keeps_days_through_as_of(env, monkeypatch):
    conn, p = env
    monkeypatch.setattr(weekly.wh, "load_games", lambda c: frame(
        [game("p00", WEEK1[0], 2027, pts=30), game("p00", WEEK1[1], 2027, pts=30), game("f2", WEEK1[0], 2027, pts=50)]))
    league = load_league(p["rosters.csv"], p["league.json"], set(IDS) | {"ghost"})
    week = LeagueWeek(2027, 1, WEEK1[0], WEEK1[-1], False)
    inp = weekly.load_inputs(conn, 2027, week, AS_OF, league, {"T00": "T01", "T01": "T00"}, proj_rows(IDS),
                             values(IDS), pd.DataFrame(columns=["return_date"]), 2.0, 1.0)
    assert "f2" in inp.actual[WEEK1[0]]
    base = {t: {d: by_value(weekly._candidates(inp, ids, d), inp.rank, inp.eligibility) for d in inp.days}
            for t, ids in inp.teams.items()}
    theirs = weekly._totals(inp, base["T01"])
    plan = swapped_plan(inp, inp.teams["T00"], base["T00"], theirs, drop="p00", add="f2", team="T00")
    for d in WEEK1[:3]:
        assert plan[d] == base["T00"][d] and "f2" not in plan[d]
    for d in WEEK1[3:]:
        assert "f2" in plan[d] and "p00" not in plan[d]


def test_uses_stored_out_until(env, monkeypatch):
    conn, _ = env
    injury = pd.DataFrame([{"player_id": "f1", "fantasy_status": "OUT", "return_date": date(2026, 11, 30)}])
    monkeypatch.setattr(weekly.wh, "load_injuries", lambda c, d: injury)
    run(env)
    monkeypatch.setattr(weekly.wh, "load_injuries",
                        lambda c, d: pd.DataFrame(columns=["player_id", "fantasy_status", "return_date"]))
    assert [o.add for o in swap_options(conn, "p00").options] == ["f2"]


def test_unplayed_free_agent_excluded(env, monkeypatch):
    conn, _ = env
    monkeypatch.setattr(weekly.wh, "load_played", lambda c, season, before: set(ROSTERED) | {"f1"})
    run(env)
    assert [o.add for o in swap_options(conn, "p00").options] == ["f1"]


def test_old_run_rejected(env):
    conn, _ = env
    run(env)
    conn.execute("UPDATE projection.matchup_run SET week_spread = NULL")
    with pytest.raises(SwapNotFound, match="has no swap inputs; run nba-analysis matchup --season 2027"):
        swap_options(conn, "p00")


def test_preseason_run_is_not_old(env):
    conn, _ = env
    run(env)
    assert conn.execute("SELECT projection_as_of FROM projection.matchup_run").fetchone() == (None,)
    assert swap_options(conn, "p00", team="T00", season=2027).options


def test_reads_stored_snapshot_day(env):
    """預測讀 projection_as_of 那天的快照：之後再新增一份快照，基準不變。"""
    conn, _ = env
    snap = proj_rows(IDS).assign(games_played=1)
    write_snapshot(conn, 2027, date(2026, 10, 20), snap, values(IDS), "h")
    run(env)
    assert conn.execute("SELECT projection_as_of FROM projection.matchup_run").fetchone() == (date(2026, 10, 20),)
    write_snapshot(conn, 2027, date(2026, 10, 21), snap.assign(pts=100.0), values(IDS), "h")
    assert swap_options(conn, "p00").win_prob == pytest.approx(stored_w(conn))


def test_snapshot_missing_rejected(env):
    conn, _ = env
    write_snapshot(conn, 2027, date(2026, 10, 20), proj_rows(IDS).assign(games_played=1), values(IDS), "h")
    run(env)
    conn.execute("DELETE FROM projection.inseason_projection")
    with pytest.raises(SwapNotFound, match="run nba-analysis matchup --season 2027"):
        swap_options(conn, "p00")


def test_errors(env):
    conn, _ = env
    with pytest.raises(SwapNotFound):
        swap_options(conn, "p00")
    with pytest.raises(SwapNotFound, match="no matchup for season 2027; run nba-analysis matchup --season 2027"):
        swap_options(conn, "p00", season=2027)
    run(env)
    with pytest.raises(SwapNotFound, match="team nope not found"):
        swap_options(conn, "p00", team="nope")
    with pytest.raises(SwapInvalid, match="p01 is not an active"):
        swap_options(conn, "p01")
    conn.execute("UPDATE league.roster SET slot = 'IL' WHERE player_id = 'p00'")
    with pytest.raises(SwapInvalid, match=r"p00 is not an active \(non-IL\) player of team T00"):
        swap_options(conn, "p00")
    conn.execute("UPDATE projection.matchup_team SET opponent = NULL WHERE team = 'T00'")
    with pytest.raises(SwapNotFound, match="team T00 has no opponent in week 1"):
        swap_options(conn, "p00")


def test_missing_roster_is_not_found(env):
    conn, _ = env
    run(env)
    conn.execute("UPDATE league.roster SET is_mine = false")
    with pytest.raises(SwapNotFound, match="league.roster has no team marked is_mine"):
        swap_options(conn, "p00")
    conn.execute("TRUNCATE league.roster")
    with pytest.raises(SwapNotFound, match="league.roster is empty") as info:
        swap_options(conn, "p00")
    assert isinstance(info.value.__cause__, LeagueError)


def test_unavailable_run_rejected(env):
    conn, _ = env
    run(env)
    conn.execute("UPDATE projection.matchup_team SET unavailable_reason = '找不到比分' WHERE team = 'T00'")
    with pytest.raises(SwapUnavailable, match="找不到比分") as info:
        swap_options(conn, "p00")
    assert isinstance(info.value, SwapNotFound)


def test_unavailable_opponent_rejected(env):
    conn, _ = env
    run(env)
    conn.execute("UPDATE projection.matchup_team SET unavailable_reason = '對手原因' WHERE team = 'T01'")
    with pytest.raises(SwapUnavailable, match="對手原因"):
        swap_options(conn, "p00")


def test_rebuild_uses_stored_score(env):
    """基準 W 與存下的相同；之後再抓到更新的比分也不影響（用 score_run_id，不是最新一次）。"""
    conn, _ = env
    add_score(conn, pts=(100.0, 40.0))
    run(env)
    assert conn.execute("SELECT score_run_id FROM projection.matchup_team WHERE team = 'T00'").fetchone()[0]
    add_score(conn, pts=(0.0, 999.0))
    assert swap_options(conn, "p00").win_prob == pytest.approx(stored_w(conn))
    assert swap_options(conn, "p01", team="T01", season=2027).win_prob == pytest.approx(stored_w(conn, "T01"))


def test_baseline_matches_unlocked_run(env):
    """as_of 當天未鎖定（open_from ＝ as_of）：基準仍與存下的 W 相同；簽入的人從 as_of 隔天才算場次。"""
    conn, _ = env
    run(env, now=datetime.combine(AS_OF, time(1), ET))
    assert conn.execute("SELECT open_from FROM projection.matchup_run").fetchone()[0] == AS_OF
    result = swap_options(conn, "p00")
    assert result.win_prob == pytest.approx(stored_w(conn))
    assert {o.add_games for o in result.options} == {4}  # as_of 當天不算


def test_old_run_without_open_from_treated_as_next_day(env):
    conn, _ = env
    run(env)
    expected = swap_options(conn, "p00")
    conn.execute("UPDATE projection.matchup_run SET open_from = NULL")
    assert swap_options(conn, "p00") == expected


def test_swapped_plan_open_day_uses_old_roster(env, monkeypatch):
    """open_from ＝ as_of：as_of 當天以舊名單重排（被丟的人可上、簽入的人不可上），新名單從隔天起。"""
    conn, p = env
    monkeypatch.setattr(weekly.wh, "load_games", lambda c: frame([]))
    league = load_league(p["rosters.csv"], p["league.json"], set(IDS) | {"ghost"})
    week = LeagueWeek(2027, 1, WEEK1[0], WEEK1[-1], False)
    inp = weekly.load_inputs(conn, 2027, week, AS_OF, league, {"T00": "T01", "T01": "T00"}, proj_rows(IDS),
                             values(IDS), pd.DataFrame(columns=["return_date"]), 2.0, 1.0,
                             open_from=AS_OF, my_team="T00")
    base = {t: {d: by_value(weekly._candidates(inp, ids, d), inp.rank, inp.eligibility) for d in inp.days}
            for t, ids in inp.teams.items()}
    theirs = weekly._totals(inp, base["T01"])
    old = weekly.recommend(inp, inp.teams["T00"], base["T00"], theirs, "T00")[0]
    plan = swapped_plan(inp, inp.teams["T00"], old, theirs, drop="p00", add="f2", team="T00")
    assert plan[AS_OF] == old[AS_OF] and "f2" not in plan[AS_OF] and "p00" in plan[AS_OF]
    assert plan[WEEK1[1]] == old[WEEK1[1]]
    assert "f2" in plan[WEEK1[3]] and "p00" not in plan[WEEK1[3]]


def test_missing_stored_score_rows_rejected(env):
    conn, _ = env
    run(env)
    conn.execute("DELETE FROM raw.yahoo_matchup_score WHERE team = 'T01'")
    with pytest.raises(SwapNotFound, match="missing rows"):
        swap_options(conn, "p00")
