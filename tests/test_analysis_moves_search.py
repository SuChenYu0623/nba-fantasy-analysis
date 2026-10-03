import numpy as np
import pandas as pd
import pytest

from analysis import moves
from analysis.categories import CATEGORIES
from analysis.league import League
from analysis.projection import PROJECTION_COLUMNS

C = len(CATEGORIES)


def state(x_rows: dict[str, list[float]], teams: dict[str, list[str]], free_agents: list[str],
          dollars: dict[str, float] | None = None) -> moves.LeagueState:
    x = pd.DataFrame.from_dict(x_rows, orient="index", columns=list(CATEGORIES))
    return moves.LeagueState(x=x, dollars=pd.Series(dollars or {}, dtype=float).reindex(x.index).fillna(0.0),
                             teams=teams, me="A", free_agents=free_agents, tau2=np.ones(C), variance_scale=1.0, source="t", missing=[])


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

    # 自由球員（5）多於我隊球員（3），錯的列步幅會落到別人的區塊或越界
    # a2 拖累 reb、a3 拖累 ast，兩人各帶 +3 pts；f_reb 補 reb、f_ast 補 ast，各自該換掉拖累自己強項的那位
    s = state({"a1": flat(0), "a2": vec(reb=-3, pts=3), "a3": vec(ast=-3, pts=3), "b1": flat(0),
               "f_reb": vec(reb=3, ast=-0.5), "f_ast": vec(ast=3, reb=-0.5),
               "f_x": vec(blk=8, pts=-9), "f_y": vec(blk=8, pts=-9), "f_z": vec(blk=8, pts=-9)},
              {"A": ["a1", "a2", "a3"], "B": ["b1"]}, ["f_x", "f_reb", "f_y", "f_z", "f_ast"])
    out = moves.waiver(s).set_index("add")
    assert set(out.index) == {"f_reb", "f_ast"}  # f_x/f_y/f_z 淨變化為負、不列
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
    s = state({"a1": flat(0), "a2": flat(0), "b1": flat(3), "b2": flat(0), "f_best": flat(2), "f_ok": flat(1)},
              {"A": ["a1", "a2"], "B": ["b1", "b2"]}, ["f_best", "f_ok"])
    out = moves.trades(s)
    two = out[out["give"].map(len) == 2]
    assert not two.empty and set(two["fill"]) == {"f_best"}


def test_two_for_one_without_free_agents():
    s = state({"a1": flat(-1), "a2": flat(-3), "b1": flat(5), "b2": flat(0)}, {"A": ["a1", "a2"], "B": ["b1", "b2"]}, [])
    two = moves.trades(s)
    two = two[two["give"].map(len) == 2]
    assert not two.empty and two["fill"].isna().all()


def test_one_for_two_drops_least_costly_player():
    s = state({"a1": flat(1), "a2": flat(3), "a3": flat(-2), "b1": flat(2), "b2": flat(2), "b3": flat(0)},
              {"A": ["a1", "a2", "a3"], "B": ["b1", "b2", "b3"]}, [])
    out = moves.trades(s)
    row = out[out["get"] == ("b1", "b2")].iloc[0]  # 每個（對象, 收到）只留最佳一筆：給出 a3（負貢獻）
    assert row["give"] == ("a3",) and row["drop"] == "a1"


def test_il_players_are_not_traded():
    def players(ids):
        rows = []
        for i, pid in enumerate(ids):
            row = dict.fromkeys(PROJECTION_COLUMNS, 1.0)
            row |= {"player_id": pid, "position": "G", "adjusted": False, "pts": 0.5 + 0.1 * i, "games": 82.0,
                    "fga": 10.0, "fgm": 5.0, "fta": 4.0, "ftm": 3.0, "tpa": 4.0, "tpm": 1.5}
            rows.append(row)
        return pd.DataFrame(rows)[PROJECTION_COLUMNS]

    slots = {"A": [("a1", "PG"), ("a_il", "IL")], "B": [("b1", "PG"), ("b2", "BN"), ("b_il", "IL")]}
    rosters = pd.DataFrame([{"team": t, "player_id": pid, "name": pid, "yahoo_positions": "PG", "slot": slot}
                            for t, ps in slots.items() for pid, slot in ps])
    s = moves.build_state(players(["a1", "a_il", "b1", "b2", "b_il"]), pd.Series(dtype=float), 41,
                          League("A", rosters), set(), dict.fromkeys(CATEGORIES, 1.0), 1.0, "t")
    out = moves.trades(s, top=1000)
    assert not out.empty
    used = {p for col in ("give", "get") for ids in out[col] for p in ids} | set(out["drop"].dropna())
    assert used and not used & {"a_il", "b_il"}


def test_only_positive_deltas_sorted():
    s = state({"a1": flat(5), "b1": flat(0)}, {"A": ["a1"], "B": ["b1"]}, [])
    assert moves.trades(s).empty
    s2 = state({"a1": flat(0), "a2": flat(1), "b1": flat(4), "b2": flat(2)}, {"A": ["a1", "a2"], "B": ["b1", "b2"]}, [])
    out = moves.trades(s2)
    assert (out["delta"] > 0).all() and out["delta"].is_monotonic_decreasing


def test_trades_keep_best_row_per_team_and_get():
    # a1、a2 任一個換 b1 都讓我隊變好；只留 ΔE 較大者（給出 a1，a2 較強）
    s = state({"a1": flat(0), "a2": flat(1), "a3": flat(1), "b1": flat(4), "b2": flat(2)},
              {"A": ["a1", "a2", "a3"], "B": ["b1", "b2"]}, [])
    out = moves.trades(s, top=1000)
    assert not out.duplicated(["team", "get"]).any()
    row = out[out["get"] == ("b1",)]
    assert len(row) == 1 and row.iloc[0]["give"] == ("a1",)


def test_trades_max_dollar_gain_filters():
    s = state({"a1": flat(0), "a2": flat(0), "b1": flat(4), "b2": flat(3)}, {"A": ["a1", "a2"], "B": ["b1", "b2"]}, [],
              {"a1": 10.0, "a2": 10.0, "b1": 30.0, "b2": 12.0})
    full = moves.trades(s, top=1000)
    near = moves.trades(s, top=1000, max_dollar_gain=5.0)
    assert (full["dollar_diff"] > 5.0).any() and not near.empty
    assert (near["dollar_diff"] <= 5.0).all() and set(near["get"]) == {("b2",)}


def test_labels_show_dash_when_no_category_improved_or_worsened():
    cats = np.array([[0.6] * C, [0.4] * C])
    gain, loss = moves._labels(cats, pd.Series([0.5] * C, index=list(CATEGORIES)))
    assert gain == [CATEGORIES[0], "—"] and loss == ["—", CATEGORIES[0]]
