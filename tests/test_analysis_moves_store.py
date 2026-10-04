from dataclasses import replace
from datetime import date

import numpy as np
import pandas as pd
import psycopg
import pytest

from analysis import moves
from analysis.categories import CATEGORIES
from tests.support import truncate_projection

C = len(CATEGORIES)


def sample(missing=(("ghost", "B"),), empty: bool = False) -> moves.Moves:
    x = pd.DataFrame({"a1": [0.0] * C, "b1": [1.0] * C}).T
    x.columns = list(CATEGORIES)
    state = moves.LeagueState(x=x, dollars=pd.Series({"a1": 1.0, "b1": 2.0}), teams={"A": ["a1"], "B": ["b1"]}, me="A",
                              free_agents=[], tau2=np.ones(C), variance_scale=2.5, source="B 季中快照 2026-11-03",
                              missing=list(missing), as_of=date(2026, 11, 3))
    waiver = pd.DataFrame({"add": ["f1", "f2"], "drop": ["a1", "a1"], "delta": [0.4, 0.1],
                           "gain_cat": ["pts", "—"], "loss_cat": ["—", "tov"]})
    win = pd.DataFrame({"team": ["B"], "give": [("a1",)], "get": [("b1", "b2")], "fill": [None], "drop": ["a2"],
                        "delta": [0.3], "opp_delta": [0.05], "gain_cat": ["reb"], "loss_cat": ["—"], "dollar_diff": [7.5]})
    near = pd.DataFrame({"team": ["B"], "give": [("a1",)], "get": [("b3",)], "fill": ["f1"], "drop": [None],
                         "delta": [0.2], "opp_delta": [-0.1], "gain_cat": ["ast"], "loss_cat": ["stl"], "dollar_diff": [-2.0]})
    if empty:
        waiver, win, near = waiver.iloc[0:0], win.iloc[0:0], near.iloc[0:0]
    return moves.Moves(state, 5.5, pd.Series(0.5, index=list(CATEGORIES)), waiver, win, near, True)


def count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM projection.{table}").fetchone()[0]


def test_write_moves_inserts_one_set(conn):
    truncate_projection(conn)
    run_id = moves.write_moves(conn, 2027, sample(), "A")
    row = conn.execute("SELECT season, source, as_of, team, my_team, variance_scale, expected_wins, category_rates, "
                       "rosters_dirty, run_at FROM projection.moves_run WHERE id = %s", (run_id,)).fetchone()
    assert row[:7] == (2027, "B 季中快照 2026-11-03", date(2026, 11, 3), "A", "A", 2.5, 5.5)
    assert row[7] == dict.fromkeys(CATEGORIES, 0.5) and row[8] is True and row[9] is not None
    assert conn.execute("SELECT rank, add_id, drop_id, delta, gain_cat, loss_cat FROM projection.moves_waiver "
                        "WHERE run_id = %s ORDER BY rank", (run_id,)).fetchall() == [
        (1, "f1", "a1", 0.4, "pts", None), (2, "f2", "a1", 0.1, None, "tov")]
    assert conn.execute("SELECT kind, rank, team, give_ids, get_ids, fill_id, drop_id, delta, opp_delta, gain_cat, "
                        "loss_cat, dollar_diff FROM projection.moves_trade WHERE run_id = %s ORDER BY kind, rank",
                        (run_id,)).fetchall() == [
        ("near_even", 1, "B", ["a1"], ["b3"], "f1", None, 0.2, -0.1, "ast", "stl", -2.0),
        ("win_win", 1, "B", ["a1"], ["b1", "b2"], None, "a2", 0.3, 0.05, "reb", None, 7.5)]
    assert conn.execute("SELECT player_id, team FROM projection.moves_missing WHERE run_id = %s",
                        (run_id,)).fetchall() == [("ghost", "B")]


def test_runs_coexist(conn):
    truncate_projection(conn)
    first = moves.write_moves(conn, 2027, sample(), "A")
    second = moves.write_moves(conn, 2027, sample(), "A")
    assert second > first
    assert count(conn, "moves_run") == 2 and count(conn, "moves_waiver") == 4 and count(conn, "moves_trade") == 4


def test_failed_write_leaves_nothing(conn):
    truncate_projection(conn)
    with pytest.raises(psycopg.errors.UniqueViolation):
        moves.write_moves(conn, 2027, sample(missing=(("ghost", "B"), ("ghost", "B"))), "A")
    assert count(conn, "moves_run") == 0 and count(conn, "moves_waiver") == 0 and count(conn, "moves_trade") == 0


def test_empty_results_still_record_run(conn):
    truncate_projection(conn)
    moves.write_moves(conn, 2027, sample(missing=(), empty=True), "A")
    assert count(conn, "moves_run") == 1
    assert count(conn, "moves_waiver") == count(conn, "moves_trade") == count(conn, "moves_missing") == 0


def test_trade_kind_is_checked_and_children_cascade(conn):
    truncate_projection(conn)
    run_id = moves.write_moves(conn, 2027, sample(), "A")
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO projection.moves_trade (run_id, kind, rank, team, give_ids, get_ids, delta, dollar_diff) "
                     "VALUES (%s, 'other', 9, 'B', ARRAY['a1'], ARRAY['b1'], 0.1, 0)", (run_id,))
    conn.execute("DELETE FROM projection.moves_run WHERE id = %s", (run_id,))
    assert count(conn, "moves_waiver") == count(conn, "moves_trade") == count(conn, "moves_missing") == 0


def test_write_moves_records_perspective_team(conn):
    truncate_projection(conn)
    m = sample()
    run_id = moves.write_moves(conn, 2027, replace(m, state=replace(m.state, me="B")), "A")
    assert conn.execute("SELECT team, my_team FROM projection.moves_run WHERE id = %s", (run_id,)).fetchone() == ("B", "A")
