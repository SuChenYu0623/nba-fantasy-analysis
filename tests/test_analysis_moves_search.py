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
