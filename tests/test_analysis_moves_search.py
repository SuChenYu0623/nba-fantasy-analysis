import numpy as np
import pandas as pd
import pytest

from analysis import moves
from analysis.categories import CATEGORIES

C = len(CATEGORIES)


def state(x_rows: dict[str, list[float]], teams: dict[str, list[str]], free_agents: list[str],
          dollars: dict[str, float] | None = None) -> moves.LeagueState:
    x = pd.DataFrame.from_dict(x_rows, orient="index", columns=list(CATEGORIES))
    return moves.LeagueState(x=x, dollars=pd.Series(dollars or {}, dtype=float).reindex(x.index).fillna(0.0),
                             teams=teams, me="A", free_agents=free_agents, tau2=np.ones(C), source="t", missing=[])


def flat(v: float) -> list[float]:
    return [v] * C


def test_current_equal_teams_is_half_of_categories():
    s = state({"a": flat(1), "b": flat(1)}, {"A": ["a"], "B": ["b"]}, [])
    e, cats = moves.current(s)
    assert e == pytest.approx(C / 2)
    assert list(cats.index) == list(CATEGORIES) and np.allclose(cats, 0.5)


def test_better_free_agent_ranks_first_and_drops_weakest():
    s = state({"a1": flat(5), "a2": flat(0), "b1": flat(3), "b2": flat(3), "f_good": flat(4), "f_bad": flat(-1)},
              {"A": ["a1", "a2"], "B": ["b1", "b2"]}, ["f_good", "f_bad"])
    out = moves.waiver(s)
    assert list(out.columns) == ["add", "drop", "delta", "gain_cat", "loss_cat"]
    assert out.iloc[0]["add"] == "f_good" and out.iloc[0]["drop"] == "a2"
    assert "f_bad" not in set(out["add"])
    assert (out["delta"] > 0).all()


def test_il_player_never_dropped():
    s = state({"a1": flat(5), "a2": flat(0), "b1": flat(3), "f": flat(4)}, {"A": ["a1", "a2"], "B": ["b1"]}, ["f"])
    out = moves.waiver(s)
    assert set(out["drop"]) <= {"a1", "a2"}


def test_no_free_agents():
    s = state({"a1": flat(1), "b1": flat(1)}, {"A": ["a1"], "B": ["b1"]}, [])
    assert moves.waiver(s).empty


def test_gain_and_loss_categories():
    add = flat(0)
    add[CATEGORIES.index("reb")] = 5.0
    add[CATEGORIES.index("ast")] = -6.0
    s = state({"a1": flat(0), "b1": flat(0), "f": add}, {"A": ["a1"], "B": ["b1"]}, ["f"])
    out = moves.waiver(s)
    assert out.empty  # reb 幾乎必勝、ast 幾乎必輸，淨變化 < 0 → 不列
    add[CATEGORIES.index("ast")] = -1.0
    s2 = state({"a1": flat(0), "b1": flat(0), "f": add}, {"A": ["a1"], "B": ["b1"]}, ["f"])
    row = moves.waiver(s2).iloc[0]
    assert (row["gain_cat"], row["loss_cat"]) == ("reb", "ast")


def test_waiver_picks_best_drop_per_free_agent():
    def vec(**kw):
        v = flat(0)
        for cat, amount in kw.items():
            v[CATEGORIES.index(cat)] = amount
        return v

    # a2 拖累 reb、a3 拖累 ast，兩人各帶 +3 pts；f_reb 補 reb、f_ast 補 ast，各自該換掉拖累自己強項的那位
    s = state({"a1": flat(0), "a2": vec(reb=-3, pts=3), "a3": vec(ast=-3, pts=3), "b1": flat(0),
               "f_reb": vec(reb=3, ast=-0.5), "f_ast": vec(ast=3, reb=-0.5)},
              {"A": ["a1", "a2", "a3"], "B": ["b1"]}, ["f_reb", "f_ast"])
    out = moves.waiver(s).set_index("add")
    assert set(out.index) == {"f_reb", "f_ast"}
    assert (out.loc["f_reb", "drop"], out.loc["f_reb", "gain_cat"]) == ("a2", "reb")
    assert (out.loc["f_ast", "drop"], out.loc["f_ast", "gain_cat"]) == ("a3", "ast")


def test_one_for_one_hand_delta_and_opponent_updated():
    s = state({"a1": flat(1), "a2": flat(1), "b1": flat(2), "b2": flat(0)},
              {"A": ["a1", "a2"], "B": ["b1", "b2"]}, [], {"a1": 5.0, "b1": 20.0})
    out = moves.trades(s)
    row = out[(out["give"] == ("a1",)) & (out["get"] == ("b1",))].iloc[0]
    base, _ = moves.current(s)
    after = state({"a2": flat(1), "b1": flat(2), "a1": flat(1), "b2": flat(0)},
                  {"A": ["b1", "a2"], "B": ["a1", "b2"]}, [])
    assert row["delta"] == pytest.approx(moves.current(after)[0] - base)
    assert row["dollar_diff"] == pytest.approx(15.0)
    assert row["fill"] is None and row["drop"] is None and row["team"] == "B"


def test_two_for_one_fills_with_best_free_agent():
    s = state({"a1": flat(1), "a2": flat(1), "b1": flat(3), "b2": flat(0), "f_best": flat(2), "f_ok": flat(1)},
              {"A": ["a1", "a2"], "B": ["b1", "b2"]}, ["f_best", "f_ok"])
    out = moves.trades(s)
    two = out[out["give"].map(len) == 2]
    assert not two.empty and set(two["fill"]) == {"f_best"}


def test_two_for_one_without_free_agents():
    s = state({"a1": flat(0), "a2": flat(0), "b1": flat(5), "b2": flat(0)}, {"A": ["a1", "a2"], "B": ["b1", "b2"]}, [])
    two = moves.trades(s)
    two = two[two["give"].map(len) == 2]
    assert not two.empty and two["fill"].isna().all()


def test_one_for_two_drops_least_costly_player():
    s = state({"a1": flat(1), "a2": flat(3), "a3": flat(-2), "b1": flat(2), "b2": flat(2), "b3": flat(0)},
              {"A": ["a1", "a2", "a3"], "B": ["b1", "b2", "b3"]}, [])
    out = moves.trades(s)
    row = out[(out["give"] == ("a1",)) & (out["get"] == ("b1", "b2"))].iloc[0]
    assert row["drop"] == "a3"


def test_il_players_are_not_traded():
    s = state({"a1": flat(0), "b1": flat(5), "b_il": flat(9)}, {"A": ["a1"], "B": ["b1"]}, [])
    out = moves.trades(s)
    assert all("b_il" not in g for g in out["get"])


def test_only_positive_deltas_sorted():
    s = state({"a1": flat(5), "b1": flat(0)}, {"A": ["a1"], "B": ["b1"]}, [])
    assert moves.trades(s).empty
    s2 = state({"a1": flat(0), "a2": flat(1), "b1": flat(4), "b2": flat(2)}, {"A": ["a1", "a2"], "B": ["b1", "b2"]}, [])
    out = moves.trades(s2)
    assert (out["delta"] > 0).all() and out["delta"].is_monotonic_decreasing
