from dataclasses import replace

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


def only(**kw) -> list[float]:
    """只有指定類別有值、其餘為 0 的每類週量。"""
    v = flat(0)
    for cat, amount in kw.items():
        v[CATEGORIES.index(cat)] = amount
    return v


def e_of(s: moves.LeagueState, teams: dict[str, list[str]], me: str) -> float:
    """手算：以 teams 為聯盟名單時 me 的 E。"""
    return moves.current(replace(s, teams=teams, me=me))[0]


def row(s: moves.LeagueState, give: tuple, get: tuple) -> pd.Series:
    out = moves._top_trades(moves._trade_pool(s), 10**6)
    hit = out[(out["give"] == give) & (out["get"] == get)]
    assert len(hit) == 1, out[["give", "get", "delta", "opp_delta"]]
    return hit.iloc[0]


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
    out = moves._top_trades(moves._trade_pool(s), moves.TRADE_TOP)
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
    out = moves._top_trades(moves._trade_pool(s), moves.TRADE_TOP)
    two = out[out["give"].map(len) == 2]
    assert not two.empty and set(two["fill"]) == {"f_best"}


def test_two_for_one_without_free_agents():
    s = state({"a1": flat(-1), "a2": flat(-3), "b1": flat(5), "b2": flat(0)}, {"A": ["a1", "a2"], "B": ["b1", "b2"]}, [])
    two = moves._top_trades(moves._trade_pool(s), moves.TRADE_TOP)
    two = two[two["give"].map(len) == 2]
    assert not two.empty and two["fill"].isna().all()


def test_one_for_two_drops_least_costly_player():
    s = state({"a1": flat(1), "a2": flat(3), "a3": flat(-2), "b1": flat(2), "b2": flat(2), "b3": flat(0)},
              {"A": ["a1", "a2", "a3"], "B": ["b1", "b2", "b3"]}, [])
    out = moves._top_trades(moves._trade_pool(s), moves.TRADE_TOP)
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
    out = moves._top_trades(moves._trade_pool(s), 1000)
    assert not out.empty
    used = {p for col in ("give", "get") for ids in out[col] for p in ids} | set(out["drop"].dropna())
    assert used and not used & {"a_il", "b_il"}


def test_only_positive_deltas_sorted():
    s = state({"a1": flat(5), "b1": flat(0)}, {"A": ["a1"], "B": ["b1"]}, [])
    assert moves._top_trades(moves._trade_pool(s), moves.TRADE_TOP).empty
    s2 = state({"a1": flat(0), "a2": flat(1), "b1": flat(4), "b2": flat(2)}, {"A": ["a1", "a2"], "B": ["b1", "b2"]}, [])
    out = moves._top_trades(moves._trade_pool(s2), moves.TRADE_TOP)
    assert (out["delta"] > 0).all() and out["delta"].is_monotonic_decreasing


def test_trades_keep_best_row_per_team_and_get():
    # B 只有一人：只有 1 換 1。a1、a2、a3 任一個換 b1 都讓我隊變好；只留 ΔE 最大者（給出最弱的 a1）
    s = state({"a1": flat(0), "a2": flat(1), "a3": flat(1), "b1": flat(4)},
              {"A": ["a1", "a2", "a3"], "B": ["b1"]}, [])
    out = moves._top_trades(moves._trade_pool(s), 1000)
    assert not out.duplicated(["team", "get"]).any()
    row = out[out["get"] == ("b1",)]
    assert len(row) == 1 and row.iloc[0]["give"] == ("a1",)


def test_near_even_filters_by_dollar_diff():
    s = state({"a1": flat(0), "a2": flat(0), "b1": flat(4), "b2": flat(3)}, {"A": ["a1", "a2"], "B": ["b1", "b2"]}, [],
              {"a1": 10.0, "a2": 10.0, "b1": 30.0, "b2": 12.0})
    pool = moves._trade_pool(s)
    near = moves.near_even_trades(pool, top=1000)
    assert (pool["dollar_diff"] > 5.0).any() and not near.empty
    assert (near["dollar_diff"] <= 5.0).all() and set(near["get"]) == {("b2",)}


def test_labels_show_dash_when_no_category_improved_or_worsened():
    cats = np.array([[0.6] * C, [0.4] * C])
    gain, loss = moves._labels(cats, pd.Series([0.5] * C, index=list(CATEGORIES)))
    assert gain == [CATEGORIES[0], "—"] and loss == ["—", CATEGORIES[0]]


def test_one_for_one_opp_delta_by_hand():
    s = state({"a1": only(pts=1, reb=-1), "a2": flat(1), "b1": only(reb=2, pts=-1), "c1": flat(0)},
              {"A": ["a1", "a2"], "B": ["b1"], "C": ["c1"]}, [])
    r = row(s, ("a1",), ("b1",))
    after = {"A": ["b1", "a2"], "B": ["a1"], "C": ["c1"]}
    assert r["delta"] == pytest.approx(e_of(s, after, "A") - e_of(s, s.teams, "A"))
    assert r["opp_delta"] == pytest.approx(e_of(s, after, "B") - e_of(s, s.teams, "B"))


def test_two_for_one_opponent_drops_least_costly_and_our_delta_uses_it():
    s = state({"a1": flat(-1), "a2": flat(-1), "b1": flat(4), "b2": flat(1), "b3": flat(-3), "c1": flat(1), "f": flat(1)},
              {"A": ["a1", "a2"], "B": ["b1", "b2", "b3"], "C": ["c1"]}, ["f"])
    r = row(s, ("a1", "a2"), ("b1",))
    assert r["fill"] == "f" and r["drop"] is None
    after = {"A": ["b1", "f"], "B": ["b2", "a1", "a2"], "C": ["c1"]}  # 對方丟掉拖累最多的 b3
    assert r["delta"] == pytest.approx(e_of(s, after, "A") - e_of(s, s.teams, "A"))
    assert r["opp_delta"] == pytest.approx(e_of(s, after, "B") - e_of(s, s.teams, "B"))


def test_each_side_picks_free_agent_by_own_expected_wins():
    s = state({"a1": only(reb=-1), "b1": only(ast=-1), "c1": flat(0), "f_reb": only(reb=1), "f_ast": only(ast=1)},
              {"A": ["a1"], "B": ["b1"], "C": ["c1"]}, ["f_reb", "f_ast"])
    assert moves._best_free_agent(s, "A") == "f_reb" and moves._best_free_agent(s, "B") == "f_ast"


def test_one_for_two_opponent_fills_with_own_best_free_agent():
    s = state({"a1": flat(0), "a2": flat(0), "a3": only(reb=-1), "b1": only(pts=1), "b2": only(stl=1), "b3": only(ast=-1),
               "c1": flat(0), "f_reb": only(reb=1), "f_ast": only(ast=1)},
              {"A": ["a1", "a2", "a3"], "B": ["b1", "b2", "b3"], "C": ["c1"]}, ["f_reb", "f_ast"])
    assert moves._best_free_agent(s, "A") == "f_reb" and moves._best_free_agent(s, "B") == "f_ast"
    r = row(s, ("a3",), ("b1", "b2"))
    assert r["fill"] is None and r["drop"] in {"a1", "a2"}
    after = {"A": [p for p in ("a1", "a2") if p != r["drop"]] + ["b1", "b2"], "B": ["b3", "a3", "f_ast"], "C": ["c1"]}
    assert r["delta"] == pytest.approx(e_of(s, after, "A") - e_of(s, s.teams, "A"))
    assert r["opp_delta"] == pytest.approx(e_of(s, after, "B") - e_of(s, s.teams, "B"))


def test_only_one_side_adds_a_free_agent_per_trade():
    # 雙方的最佳自由球員都是 f：2 換 1 只有我方補 f（對方丟人）；1 換 2 只有對方補 f（我方丟人）
    s = state({"a1": flat(0), "a2": flat(0), "a3": flat(-2), "b1": flat(2), "b2": flat(2), "b3": flat(-3), "c1": flat(0),
               "f": flat(1), "g": flat(0.5)},
              {"A": ["a1", "a2", "a3"], "B": ["b1", "b2", "b3"], "C": ["c1"]}, ["f", "g"])
    assert moves._best_free_agent(s, "A") == moves._best_free_agent(s, "B") == "f"
    out = moves._top_trades(moves._trade_pool(s), 10**6)
    two = out[out["give"].map(len) == 2]
    assert not two.empty and set(two["fill"]) == {"f"} and two["drop"].map(lambda d: d is None).all()
    r = row(s, ("a3",), ("b1", "b2"))
    assert r["fill"] is None
    after = {"A": [p for p in ("a1", "a2") if p != r["drop"]] + ["b1", "b2"], "B": ["b3", "a3", "f"], "C": ["c1"]}
    assert r["opp_delta"] == pytest.approx(e_of(s, after, "B") - e_of(s, s.teams, "B"))


def test_one_for_two_without_free_agents_opponent_stays_short():
    s = state({"a1": flat(0), "a2": flat(0), "a3": flat(-2), "b1": flat(2), "b2": flat(2), "b3": flat(0), "c1": flat(0)},
              {"A": ["a1", "a2", "a3"], "B": ["b1", "b2", "b3"], "C": ["c1"]}, [])
    r = row(s, ("a3",), ("b1", "b2"))
    after = {"A": [p for p in ("a1", "a2") if p != r["drop"]] + ["b1", "b2"], "B": ["b3", "a3"], "C": ["c1"]}
    assert r["delta"] == pytest.approx(e_of(s, after, "A") - e_of(s, s.teams, "A"))
    assert r["opp_delta"] == pytest.approx(e_of(s, after, "B") - e_of(s, s.teams, "B"))


def test_unprojected_roster_player_counts_as_zero():
    # ghost 在名單上但沒有預測：週量視為 0、仍佔一個名額（與 team_amounts、len(roster) 一致）
    s = state({"a1": flat(-1), "b1": flat(2), "c1": flat(0)}, {"A": ["a1"], "B": ["b1", "ghost"], "C": ["c1"]}, [])
    r = row(s, ("a1",), ("ghost",))
    after = {"A": ["ghost"], "B": ["b1", "a1"], "C": ["c1"]}
    assert r["delta"] == pytest.approx(e_of(s, after, "A") - e_of(s, s.teams, "A"))
    assert r["opp_delta"] == pytest.approx(e_of(s, after, "B") - e_of(s, s.teams, "B"))


def test_opponent_with_empty_roster_is_skipped():
    s = state({"a1": flat(-1), "a2": flat(0), "c1": flat(1), "c2": flat(0)},
              {"A": ["a1", "a2"], "B": [], "C": ["c1", "c2"]}, [])
    out = moves._top_trades(moves._trade_pool(s), 1000)
    assert not out.empty and set(out["team"]) == {"C"}


def test_unplayed_opponent_not_in_get_but_droppable():
    # u 本季沒上場：不能收到，但對方 2 換 1 時可以丟掉 u
    s = replace(state({"m1": flat(-1), "m2": flat(-1), "a": flat(4), "u": flat(-3), "c1": flat(1)},
                      {"A": ["m1", "m2"], "B": ["a", "u"], "C": ["c1"]}, []),
                played=frozenset({"m1", "m2", "a", "c1"}))
    pool = moves._trade_pool(s)
    assert not pool.empty and not pool["get"].map(lambda g: "u" in g).any()
    two = pool[(pool["give"].map(len) == 2) & (pool["get"] == ("a",))]
    assert len(two) == 1
    after = {"A": ["a"], "B": ["m1", "m2"], "C": ["c1"]}  # 對方收 2 人、丟掉 u
    assert two.iloc[0]["delta"] == pytest.approx(e_of(s, after, "A") - e_of(s, s.teams, "A"))
    assert two.iloc[0]["opp_delta"] == pytest.approx(e_of(s, after, "B") - e_of(s, s.teams, "B"))


def test_my_unplayed_player_can_be_given():
    s = replace(state({"u": flat(-2), "b1": flat(2), "c1": flat(0)}, {"A": ["u"], "B": ["b1"], "C": ["c1"]}, []),
                played=frozenset({"b1", "c1"}))
    assert row(s, ("u",), ("b1",))["delta"] > 0


def test_pool_is_not_deduplicated_and_has_opp_delta_of_both_signs():
    rng = np.random.default_rng(2)
    teams = {t: [f"{t}{i}" for i in range(5)] for t in "ABCD"}
    ids = [p for v in teams.values() for p in v] + ["f1", "f2"]
    x = pd.DataFrame(rng.normal(0, 3, (len(ids), C)), index=ids, columns=list(CATEGORIES))
    s = moves.LeagueState(x=x, dollars=pd.Series(rng.uniform(0, 30, len(ids)), index=ids), teams=teams, me="A",
                          free_agents=["f1", "f2"], tau2=np.ones(C) * 20, variance_scale=2.0, source="t", missing=[])
    pool = moves._trade_pool(s)
    assert list(pool.columns) == moves.TRADE_COLUMNS
    assert (pool["delta"] > 0).all() and pool["delta"].is_monotonic_decreasing
    assert np.isfinite(pool["opp_delta"].astype(float)).all()
    assert (pool["opp_delta"] >= 0).any() and (pool["opp_delta"] < 0).any()
    # 不去重：每個（對象, 給出, 收到）一筆，同一個（對象, 收到）可有多種給法
    assert not pool.duplicated(["team", "give", "get"]).any() and pool.duplicated(["team", "get"]).any()
    for r in pool.itertuples(index=False):
        assert r.dollar_diff == pytest.approx(s.dollars[list(r.get)].sum() - s.dollars[list(r.give)].sum())


def pool_of(deltas, opp, dollars) -> pd.DataFrame:
    n = len(deltas)
    return pd.DataFrame({"team": ["B"] * n, "give": [(f"a{i}",) for i in range(n)], "get": [(f"b{i}",) for i in range(n)],
                         "fill": [np.nan] * n, "drop": [np.nan] * n, "delta": deltas, "opp_delta": opp,
                         "gain_cat": ["pts"] * n, "loss_cat": ["—"] * n, "dollar_diff": dollars})


def test_win_win_keeps_non_negative_opponent_delta_in_order():
    pool = pool_of([0.5, 0.4, 0.3, 0.2], [-0.01, 0.0, 0.3, 0.1], [50.0, 0.0, 5.0, 6.0])
    out = moves.win_win_trades(pool)
    assert list(out["get"]) == [("b1",), ("b2",), ("b3",)] and list(out["opp_delta"]) == [0.0, 0.3, 0.1]
    assert out["fill"].tolist() == [None] * 3 and out["drop"].tolist() == [None] * 3
    assert list(moves.win_win_trades(pool, top=2)["get"]) == [("b1",), ("b2",)]


def test_win_win_dollar_gain_cap_boundary_and_filter_before_dedupe():
    # 同一個（對象, 收到）：我方 ΔE 最大的 a0 金額差 +10.01 被擋，a1 恰 +10 留下；b3 只有 +10.01 的給法，整筆不列
    pool = pool_of([0.5, 0.3, 0.2], [0.1, 0.1, 0.1], [10.01, 10.0, 10.01])
    pool["get"] = [("b0",), ("b0",), ("b3",)]
    out = moves.win_win_trades(pool)
    assert list(zip(out["give"], out["get"])) == [(("a1",), ("b0",))]


def test_near_even_rule_unchanged_and_carries_opp_delta():
    pool = pool_of([0.5, 0.4, 0.3, 0.2], [-0.01, 0.0, 0.3, 0.1], [50.0, 0.0, 5.0, 6.0])
    out = moves.near_even_trades(pool)
    assert list(out["get"]) == [("b1",), ("b2",)] and list(out["opp_delta"]) == [0.0, 0.3]
    assert list(out.columns) == moves.TRADE_COLUMNS
    assert list(moves.near_even_trades(pool, top=1)["get"]) == [("b1",)]


def test_tables_filter_before_dedupe():
    # 同一個（對象, 收到）有三種給法：我方 ΔE 最大的 a0 讓對方變差、金額差也大；a1 雙贏又接近等值；a2 也符合但我方 ΔE 較小
    pool = pool_of([0.5, 0.3, 0.25, 0.2], [-0.1, 0.1, 0.3, 0.2], [20.0, 1.0, 0.0, 0.0])
    pool["get"] = [("b0",), ("b0",), ("b0",), ("b3",)]
    for table in (moves.win_win_trades(pool), moves.near_even_trades(pool)):
        assert list(zip(table["give"], table["get"])) == [(("a1",), ("b0",)), (("a3",), ("b3",))]
