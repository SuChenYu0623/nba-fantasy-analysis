from dataclasses import replace
from datetime import date

import numpy as np
import pandas as pd
import psycopg
import pytest

from analysis import weekly
from analysis.calendar import LeagueWeek
from analysis.categories import CATEGORIES, STAT_COLUMNS
from tests.support import truncate_projection

C, S = len(CATEGORIES), len(STAT_COLUMNS)
MON, TUE = date(2026, 11, 2), date(2026, 11, 3)


def stats(**kw) -> np.ndarray:
    v = np.zeros(S)
    for k, val in kw.items():
        v[STAT_COLUMNS.index(k)] = val
    return v


def sample(teams=("A", "B", "C")) -> weekly.Matchup:
    a_actual = stats(fgm=5, fga=10, pts=30, tov=2)
    stream = pd.DataFrame({"add": ["f1"], "drop": ["a2"], "add_games": [3], "delta": [0.4],
                           "gain_cat": ["pts"], "loss_cat": [None]})
    built = {
        "A": weekly.TeamWeek("A", "B", {MON: {"a1": "PG", "a2": "BN"}, TUE: {"a1": "Util", "a2": "BN"}}, True,
                             a_actual, a_actual * 2, 1, 1, np.full(C, 0.6), 0.75, 6.6, stream,
                             bench_gain={TUE: {"a2": 0.02}}, score_run_id=7),
        "B": weekly.TeamWeek("B", "A", {MON: {"b1": "C"}, TUE: {}}, True, np.zeros(S), np.zeros(S), 0, 1,
                             np.full(C, 0.4), 0.25, 4.4, weekly._no_streams(), score_run_id=7),
        "C": weekly.TeamWeek("C", None, {MON: {}, TUE: {}}, False, np.zeros(S), np.zeros(S), 0, 0, None, None, None,
                             weekly._no_streams()),
    }
    week = LeagueWeek(2027, 3, MON, date(2026, 11, 8), False)
    return weekly.Matchup(week, MON, "B 季中快照 2026-11-01", "A", 3.0, True, [built[t] for t in teams],
                           2.5, "g", date(2026, 11, 1), {"a1": date(2026, 11, 5)}, TUE)


def count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM projection.{table}").fetchone()[0]


def test_display_values():
    out = dict(zip(CATEGORIES, weekly.display(stats(fgm=5, fga=10, tpm=0, tpa=0, pts=30, tov=2))))
    assert out["fg_pct"] == 0.5 and out["tp_pct"] is None and out["ft_pct"] is None
    assert out["pts"] == 30.0 and out["tov"] == 2.0 and out["dd"] == 0.0


def test_write_matchup_inserts_one_run(conn):
    truncate_projection(conn)
    run_id = weekly.write_matchup(conn, sample())
    row = conn.execute("SELECT season, week, week_start, week_end, as_of, source, my_team, variance_scale, rosters_dirty, "
                       "run_at, week_spread, method, projection_as_of FROM projection.matchup_run WHERE id = %s", (run_id,)).fetchone()
    assert row[:9] == (2027, 3, MON, date(2026, 11, 8), MON, "B 季中快照 2026-11-01", "A", 3.0, True) and row[9]
    assert (row[10], row[11], row[12]) == (2.5, "g", date(2026, 11, 1))
    assert conn.execute("SELECT open_from FROM projection.matchup_run WHERE id = %s", (run_id,)).fetchone() == (TUE,)
    assert conn.execute("SELECT team, score_run_id, unavailable_reason FROM projection.matchup_team WHERE run_id = %s "
                        "ORDER BY team", (run_id,)).fetchall() == [("A", 7, None), ("B", 7, None), ("C", None, None)]
    assert conn.execute("SELECT player_id, return_date FROM projection.matchup_out WHERE run_id = %s",
                        (run_id,)).fetchall() == [("a1", date(2026, 11, 5))]
    assert conn.execute("SELECT team, opponent, win_prob_week, expected_wins, games_played, games_remaining "
                        "FROM projection.matchup_team WHERE run_id = %s ORDER BY team", (run_id,)).fetchall() == [
        ("A", "B", 0.75, 6.6, 1, 1), ("B", "A", 0.25, 4.4, 0, 1), ("C", None, None, None, 0, 0)]
    cats = {(r[0], r[1]): r[2:] for r in conn.execute(
        "SELECT team, category, actual, projected, win_prob FROM projection.matchup_category WHERE run_id = %s", (run_id,))}
    assert len(cats) == 3 * C
    assert cats[("A", "fg_pct")] == (0.5, 0.5, 0.6) and cats[("A", "pts")] == (30.0, 60.0, 0.6)
    assert cats[("A", "ft_pct")] == (None, None, 0.6) and cats[("A", "tov")] == (2.0, 4.0, 0.6)
    assert cats[("C", "pts")] == (0.0, 0.0, None)
    # recommended ＝ 隊伍有建議且當天 ≥ open_from；bench_gain 只寫在建議坐板凳的列
    assert conn.execute("SELECT team, game_date, player_id, slot, recommended, bench_gain FROM projection.matchup_lineup "
                        "WHERE run_id = %s ORDER BY team, game_date, player_id", (run_id,)).fetchall() == [
        ("A", MON, "a1", "PG", False, None), ("A", MON, "a2", "BN", False, None), ("A", TUE, "a1", "Util", True, None),
        ("A", TUE, "a2", "BN", True, 0.02), ("B", MON, "b1", "C", False, None)]
    assert conn.execute("SELECT team, rank, add_id, drop_id, add_games, delta, gain_cat, loss_cat "
                        "FROM projection.matchup_stream WHERE run_id = %s", (run_id,)).fetchall() == [
        ("A", 1, "f1", "a2", 3, 0.4, "pts", None)]


def test_runs_coexist(conn):
    truncate_projection(conn)
    first = weekly.write_matchup(conn, sample())
    second = weekly.write_matchup(conn, sample())
    assert second > first and count(conn, "matchup_run") == 2 and count(conn, "matchup_team") == 6


def test_failed_write_leaves_nothing(conn):
    truncate_projection(conn)
    with pytest.raises(psycopg.errors.UniqueViolation):
        weekly.write_matchup(conn, sample(teams=("A", "B", "A")))
    assert count(conn, "matchup_run") == count(conn, "matchup_team") == count(conn, "matchup_category") == 0


def test_slot_is_checked_and_children_cascade(conn):
    truncate_projection(conn)
    run_id = weekly.write_matchup(conn, sample())
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO projection.matchup_lineup (run_id, team, game_date, player_id, slot, recommended) "
                     "VALUES (%s, 'A', '2026-11-04', 'a1', 'IL', false)", (run_id,))
    conn.execute("DELETE FROM projection.matchup_run WHERE id = %s", (run_id,))
    assert sum(count(conn, t) for t in ("matchup_team", "matchup_category", "matchup_lineup", "matchup_stream")) == 0


def test_write_matchup_open_day_and_unavailable_reason(conn):
    truncate_projection(conn)
    m = sample()
    reason = "找不到涵蓋到 2026-11-01 的 Yahoo 比分"
    teams = [replace(t, recommended=False, win_probs=None, win_prob_week=None, expected_wins=None,
                     streams=weekly._no_streams(), bench_gain={}, score_run_id=None, unavailable_reason=reason)
             if t.team in ("A", "B") else t for t in m.teams]
    run_id = weekly.write_matchup(conn, replace(m, teams=teams, open_from=MON))
    assert conn.execute("SELECT open_from FROM projection.matchup_run").fetchone() == (MON,)
    assert conn.execute("SELECT team, win_prob_week, score_run_id, unavailable_reason FROM projection.matchup_team "
                        "WHERE run_id = %s ORDER BY team", (run_id,)).fetchall() == [
        ("A", None, None, reason), ("B", None, None, reason), ("C", None, None, None)]
    assert conn.execute("SELECT bool_or(recommended), count(bench_gain) FROM projection.matchup_lineup").fetchone() == (
        False, 0)
    # 不出建議的隊不留推估值：類別列仍在，actual／projected／win_prob 都是 NULL
    assert conn.execute("SELECT team, count(*), count(actual), count(projected), count(win_prob) "
                        "FROM projection.matchup_category WHERE team IN ('A', 'B') GROUP BY team ORDER BY team"
                        ).fetchall() == [("A", C, 0, 0, 0), ("B", C, 0, 0, 0)]
    assert conn.execute("SELECT actual FROM projection.matchup_category WHERE team = 'C' AND category = 'pts'"
                        ).fetchone() == (0.0,)  # 其他隊照常寫
    assert count(conn, "matchup_stream") == 0


def test_open_day_is_recommended(conn):
    truncate_projection(conn)
    run_id = weekly.write_matchup(conn, replace(sample(), open_from=MON))
    assert conn.execute("SELECT game_date, bool_and(recommended) FROM projection.matchup_lineup WHERE run_id = %s "
                        "AND team = 'A' GROUP BY game_date ORDER BY game_date", (run_id,)).fetchall() == [
        (MON, True), (TUE, True)]
