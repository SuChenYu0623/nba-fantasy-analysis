from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

from analysis import weekly
from analysis.calendar import LeagueWeek
from analysis.categories import CATEGORIES, STAT_COLUMNS
from analysis.league import League
from analysis.lineup import eligible
from analysis.matchup import week_win_prob
from analysis.projection import PROJECTION_COLUMNS
from tests.analysis_support import frame, game

C, S = len(CATEGORIES), len(STAT_COLUMNS)
DAYS = [date(2026, 11, 2) + timedelta(days=i) for i in range(7)]  # 週一到週日
BEFORE = DAYS[0] - timedelta(days=1)
PCT = {"fg_pct": 0.5, "ft_pct": 0.8, "tp_pct": 0.4}
ANY = "PG,SG,SF,PF,C"


def stats(**kw) -> np.ndarray:
    v = np.zeros(S)
    for k, val in kw.items():
        v[STAT_COLUMNS.index(k)] = val
    return v


def make(teams, per_game, *, as_of=BEFORE, scheduled=None, actual=None, dnp=None, out_until=None, opponents=None,
         free_agents=(), tau2=1.0, week_tau2=None, rank=None, open_from=None, my_team="", scores=None,
         unavailable=None, locked_slots=None) -> weekly.WeekInputs:
    ids = [p for members in teams.values() for p in members] + list(free_agents)
    return weekly.WeekInputs(
        days=DAYS, as_of=as_of, open_from=as_of + timedelta(days=1) if open_from is None else open_from,
        my_team=my_team, scores=scores or {}, unavailable=unavailable or {}, locked_slots=locked_slots or {},
        teams=teams,
        opponents={"A": "B", "B": "A"} if opponents is None else opponents,
        per_game=per_game, rank=rank or {p: float(i) for i, p in enumerate(ids)},
        eligibility={p: eligible(ANY) for p in ids},
        scheduled={d: set(ids) for d in DAYS} if scheduled is None else scheduled,
        out_until=out_until or {}, actual=actual or {}, dnp=dnp or {}, pct=PCT, tau2=np.full(C, tau2),
        week_tau2=np.full(C, tau2 if week_tau2 is None else week_tau2), free_agents=list(free_agents))


def team(results, name) -> weekly.TeamWeek:
    return next(t for t in results if t.team == name)


def test_linear_matches_hand_calculation():
    t = stats(fgm=6, fga=10, ftm=3, fta=5, tpm=3, tpa=5, pts=20, reb=4, tov=3, dd=1)
    x = dict(zip(CATEGORIES, weekly.linear(t, PCT)))
    assert x["fg_pct"] == pytest.approx(1.0) and x["ft_pct"] == pytest.approx(-1.0) and x["tp_pct"] == pytest.approx(1.0)
    assert (x["pts"], x["reb"], x["tov"], x["dd"], x["ast"]) == (20.0, 4.0, -3.0, 1.0, 0.0)
    assert weekly.linear(np.stack([t, 2 * t]), PCT).shape == (2, C)


def test_league_pct_weights_by_projected_games():
    df = pd.DataFrame([stats(fgm=5, fga=10), stats(fgm=1, fga=10), stats(fgm=10, fga=10)],
                      index=["p1", "p2", "p3"], columns=list(STAT_COLUMNS))
    pct = weekly.league_pct(df, pd.Series({"p1": 10.0, "p2": 30.0, "p3": 82.0}), ["p1", "p2"])
    assert pct["fg_pct"] == pytest.approx((50 + 30) / (100 + 300)) and pct["ft_pct"] == 0.0


def test_game_variance_divides_weekly_variance_by_games_per_week():
    rows = [{"season": 2026, "week_num": w, "player_id": "a", "games_played": 3 + w % 2,
             **{c: float(w % 3) for c in STAT_COLUMNS}} for w in range(1, 17)]
    rows += [{"season": 2026, "week_num": w, "player_id": "short", "games_played": 10,
              **{c: 9.0 * w for c in STAT_COLUMNS}} for w in range(1, 4)]
    pw = pd.DataFrame(rows)
    tau2 = weekly.game_variance(pw)
    expected = weekly.weekly_variance(pw)
    assert tau2.tolist() == pytest.approx([expected[c] / 3.5 for c in CATEGORIES])


def test_past_days_use_actual_and_future_days_use_projection():
    actual = {DAYS[0]: {"a": stats(pts=30)}, DAYS[1]: {"a": stats(pts=10)}, DAYS[2]: {"a": stats(pts=5)}}
    inp = make({"A": ["a"], "B": ["b"]}, {"a": stats(pts=20), "b": stats(pts=20)}, as_of=DAYS[2], actual=actual)
    a = team(weekly.compute(inp), "A")
    pts = CATEGORIES.index("pts")
    assert (a.played, a.remaining) == (3, 4)  # as_of 當天已有實際紀錄就用實際
    assert a.actual[STAT_COLUMNS.index("pts")] == 45 and a.projected[STAT_COLUMNS.index("pts")] == 45 + 4 * 20
    b = team(weekly.compute(inp), "B")
    assert (b.played, b.remaining) == (0, 5)  # b 前兩天沒有實際數據：沒上場
    assert b.lineup[DAYS[0]] == {"b": "BN"} and b.lineup[DAYS[3]] == {"b": "PG"}
    assert a.win_probs[pts] == pytest.approx(norm.cdf((45 + 80 - 100) / np.sqrt(9)))


def test_dnp_on_as_of_day_is_neither_played_nor_remaining():
    # as_of 當天已有逐場紀錄但沒上場（DNP）：當天已結束，不再當作未發生的先發
    inp = make({"A": ["a", "d"], "B": ["b"]}, {p: stats(pts=10) for p in ("a", "d", "b")}, as_of=DAYS[3],
               dnp={DAYS[3]: {"d"}})
    a = team(weekly.compute(inp), "A")
    assert (a.played, a.remaining) == (0, 4 + 3)
    assert a.lineup[DAYS[3]] == {"a": "PG", "d": "BN"}


def test_traded_player_counts_past_box_scores_and_current_team_schedule():
    # 週中被交易：已發生日依實際 box score（不論當時球隊），未發生日依目前球隊的賽程
    scheduled = {d: ({"t"} if d >= DAYS[3] else set()) | {"b"} for d in DAYS}
    inp = make({"A": ["t"], "B": ["b"]}, {"t": stats(pts=10), "b": stats(pts=10)}, as_of=DAYS[2],
               actual={DAYS[0]: {"t": stats(pts=7)}}, scheduled=scheduled)
    t = team(weekly.compute(inp), "A")
    assert (t.played, t.remaining) == (1, 4)
    assert DAYS[1] not in [d for d, s in t.lineup.items() if s] and t.lineup[DAYS[0]] == {"t": "PG"}


def test_injured_player_sits_until_return_date():
    inp = make({"A": ["a", "x"], "B": ["b"]}, {p: stats(pts=10) for p in ("a", "x", "b")}, out_until={"x": DAYS[3]},
               opponents={})
    a = team(weekly.compute(inp), "A")
    assert all(a.lineup[d]["x"] == "BN" for d in DAYS[:3]) and all(a.lineup[d]["x"] != "BN" for d in DAYS[3:])
    assert a.remaining == 7 + 4


def test_player_without_projection_is_zero_and_ranked_last():
    ids = [f"p{i}" for i in range(10)]
    inp = make({"A": ids + ["ghost"], "B": ["b"]}, {p: stats(pts=10) for p in ids + ["b"]}, opponents={})
    a = team(weekly.compute(inp), "A")
    assert all(a.lineup[d]["ghost"] == "BN" for d in DAYS)
    assert a.projected[STAT_COLUMNS.index("pts")] == 10 * 10 * 7


def test_probs_decided_by_actual_when_no_games_remain():
    inp = make({"A": ["a"], "B": ["b"]}, {})
    a = weekly.Totals(stats(pts=30, fgm=5, fga=10, tov=2), np.zeros(S), 3, 0)
    b = weekly.Totals(stats(pts=20, fgm=6, fga=10, tov=2), np.zeros(S), 3, 0)
    p = dict(zip(CATEGORIES, weekly.category_probs(inp, a, b)))
    assert (p["pts"], p["fg_pct"], p["tov"], p["ft_pct"]) == (1.0, 0.0, 0.5, 0.5)


def test_fewer_remaining_games_is_more_certain():
    inp = make({"A": ["a"], "B": ["b"]}, {})
    lead = stats(pts=10)
    many = weekly.category_probs(inp, weekly.Totals(lead, np.zeros(S), 0, 20), weekly.Totals(np.zeros(S), np.zeros(S), 0, 20))
    few = weekly.category_probs(inp, weekly.Totals(lead, np.zeros(S), 0, 2), weekly.Totals(np.zeros(S), np.zeros(S), 0, 2))
    pts = CATEGORIES.index("pts")
    assert 0.5 < many[pts] < few[pts] < 1.0


def test_recommendation_benches_least_valuable_and_keeps_locked_days():
    mine = [f"a{i}" for i in range(10)] + ["tov"]
    theirs = [f"b{i}" for i in range(10)]
    per_game = {p: stats(pts=10, tov=1) for p in mine + theirs} | {"tov": stats(tov=10)}
    rank = {"tov": 0.0} | {p: float(i + 1) for i, p in enumerate(mine[:-1] + theirs)}  # tov 每場排名最高
    inp = make({"A": mine, "B": theirs}, per_game, as_of=DAYS[0], rank=rank, tau2=4.0)
    a = team(weekly.compute(inp), "A")
    assert a.recommended
    assert a.lineup[DAYS[0]]["tov"] != "BN" and a.lineup[DAYS[0]]["a9"] == "BN"  # as_of 當天已鎖定：依價值
    assert all(a.lineup[d]["tov"] == "BN" for d in DAYS[1:])                      # 之後依目標函數坐板凳
    assert all(sum(s != "BN" for s in a.lineup[d].values()) == 10 for d in DAYS)
    b = team(weekly.compute(inp), "B")
    assert b.recommended and b.expected_wins == pytest.approx(float(b.win_probs.sum()))
    assert b.win_prob_week == week_win_prob(b.win_probs)


def pivot_league() -> weekly.WeekInputs:
    """只有最後一天有比賽、我方 3 人搶 2 個 Util：z 穩贏 ast、stl、blk、dd、tpm，穩輸 fg_pct、ft_pct、tp_pct、tov；
    pts 原本 50%、reb 原本必輸。x 上場時 pts 勝率約 0.70；y 上場時 reb 勝率約 0.30。"""
    per_game = {"z": stats(ast=20, stl=20, blk=20, dd=20, tpm=20, tpa=100, tov=20, pts=10),
                "x": stats(pts=0.9), "y": stats(reb=5.1),
                "b": stats(pts=10, reb=6, fgm=20, fga=20, ftm=50, fta=50)}
    scheduled = {d: set() for d in DAYS} | {DAYS[6]: {"z", "x", "y", "b"}}
    inp = make({"A": ["z", "x", "y"], "B": ["b"]}, per_game, as_of=DAYS[5], scheduled=scheduled,
               rank={"z": 0.0, "y": 1.0, "x": 2.0, "b": 3.0})
    return replace(inp, eligibility={"z": eligible(""), "x": eligible(""), "y": eligible(""), "b": eligible(ANY)})


def test_recommendation_maximises_week_win_prob_not_expected_wins():
    inp = pivot_league()
    theirs = weekly.Totals(np.zeros(S), inp.per_game["b"], 0, 1)

    def objective(starters):
        return weekly.objective(
            inp, weekly.Totals(np.zeros(S), sum(inp.per_game[p] for p in starters), 0, len(starters)), theirs)

    (w_x, e_x), (w_y, e_y) = objective(["z", "x"]), objective(["z", "y"])
    assert w_x > w_y and e_x < e_y  # 讓 x 上場 W 較高、讓 y 上場 E 較高
    a = team(weekly.compute(inp), "A")
    assert a.lineup[DAYS[6]] == {"z": "Util", "x": "Util", "y": "BN"}
    assert a.win_prob_week == pytest.approx(w_x) and a.expected_wins == pytest.approx(e_x)


def test_recommendation_falls_back_to_expected_wins_when_week_is_locked():
    # 我方穩贏 6 類（W ＝ 1，不論誰上場）：W 同分時依 E，排名最高但只會增加失誤的 tov 坐板凳
    mine = [f"a{i}" for i in range(10)] + ["tov"]
    per_game = {p: stats(pts=20, reb=20, ast=20, stl=20, blk=20, dd=20) for p in mine[:-1]} | {"tov": stats(tov=10),
                                                                                               "b": stats()}
    rank = {"tov": 0.0} | {p: float(i + 1) for i, p in enumerate(mine[:-1] + ["b"])}
    a = team(weekly.compute(make({"A": mine, "B": ["b"]}, per_game, rank=rank)), "A")
    assert a.win_prob_week == 1.0
    assert all(a.lineup[d]["tov"] == "BN" for d in DAYS)


def test_opponent_lineup_is_by_value_in_my_perspective():
    mine = ["a"]
    theirs = [f"b{i}" for i in range(10)] + ["tov"]
    per_game = {p: stats(pts=10, tov=1) for p in mine + theirs} | {"tov": stats(tov=10)}
    rank = {"tov": 0.0} | {p: float(i + 1) for i, p in enumerate(mine + theirs[:-1])}
    inp = make({"A": mine, "B": theirs}, per_game, rank=rank)
    a = team(weekly.compute(inp), "A")
    tov = CATEGORIES.index("tov")
    # 對手依價值排：tov 每天先發，對手 7 天 TO ＝ 9 × 7 × 1 + 7 × 10
    expected = norm.cdf((-7 - (-(9 * 7 + 70))) / np.sqrt((7 + 70) * 1.0))
    assert a.win_probs[tov] == pytest.approx(expected)


def test_team_without_opponent_only_gets_lineup():
    inp = make({"A": ["a"], "B": ["b"]}, {"a": stats(pts=10), "b": stats(pts=10)}, opponents={}, free_agents=["f"])
    a = team(weekly.compute(inp), "A")
    assert a.opponent is None and a.win_probs is None and a.win_prob_week is None and a.expected_wins is None
    assert not a.recommended
    assert a.streams.empty and a.remaining == 7


def test_build_inputs_from_frames():
    week = LeagueWeek(2027, 3, DAYS[0], DAYS[-1], False)
    rosters = pd.DataFrame([
        {"team": "A", "player_id": "a", "name": "a", "yahoo_positions": "PG,SG", "slot": "PG"},
        {"team": "A", "player_id": "hurt", "name": "h", "yahoo_positions": "C", "slot": "IL"},
        {"team": "B", "player_id": "b", "name": "b", "yahoo_positions": "C", "slot": "C"},
    ])
    league = League("A", rosters)
    proj = pd.DataFrame([dict.fromkeys(PROJECTION_COLUMNS, 1.0) | {"player_id": p, "position": "G", "adjusted": False,
                                                                   "games": 50.0, "fgm": 4.0, "fga": 10.0, "dd_rate": 0.25}
                         for p in ("a", "hurt", "b", "f", "cut")])
    proj.loc[proj["player_id"] == "hurt", "fgm"] = 10.0
    values = pd.DataFrame({"player_id": ["a", "b", "f", "cut"], "per_game_rank": [2, 1, 3, None]})
    players = pd.DataFrame({"player_id": ["a", "hurt", "b", "f", "cut"], "display_name": list("ahbfc"),
                            "current_team_id": ["1", "1", "2", "2", "1"], "position": ["G", "C", "C", "C", None],
                            "on_current_roster": [True, True, True, True, False]})
    schedule = pd.DataFrame({"season": 2027, "game_date": [DAYS[0], DAYS[1], DAYS[1]], "team_id": ["1", "1", "2"]})
    games = frame([game("a", DAYS[0], 2027, pts=12, dd=1), game("b", DAYS[0], 2027, team_id="9", pts=8),
                   game("b", DAYS[1], 2027, minutes=0), game("a", DAYS[2], 2027, pts=99),
                   game("a", BEFORE, 2027, pts=50)])
    adjustments = pd.DataFrame({"return_date": [DAYS[4], None], "minutes": [None, 20.0]}, index=["f", "b"])
    inp = weekly.build_inputs(week, DAYS[1], league, {"A": "B", "B": "A"}, proj, values, players, schedule, games,
                              adjustments, np.full(C, 2.0), 1.0)
    assert inp.days == DAYS and inp.teams == {"A": ["a"], "B": ["b"]}
    assert inp.per_game["a"][STAT_COLUMNS.index("dd")] == 0.25
    assert inp.rank == {"a": 2.0, "b": 1.0, "f": 3.0}
    assert inp.eligibility["a"] == eligible("PG,SG") and inp.eligibility["f"] == eligible("C")  # 自由球員用 ESPN 位置
    assert inp.eligibility["cut"] == {"Util"}
    assert inp.scheduled[DAYS[0]] == {"a", "hurt"} and inp.scheduled[DAYS[1]] == {"a", "hurt", "b", "f"}
    assert inp.scheduled[DAYS[2]] == set()  # cut 不在 NBA 名單上
    assert set(inp.actual) == {DAYS[0]} and set(inp.actual[DAYS[0]]) == {"a", "b"}  # 只取本週、as_of 以前、有上場
    assert inp.actual[DAYS[0]]["a"][STAT_COLUMNS.index("pts")] == 12
    assert inp.dnp == {DAYS[1]: {"b"}}  # as_of 當天有紀錄但上場時間 0
    assert inp.out_until == {"f": DAYS[4]} and not inp.available("f", DAYS[3]) and inp.available("f", DAYS[4])
    assert inp.pct["fg_pct"] == pytest.approx(0.4)  # IL 的 hurt 不計入聯盟命中率
    assert inp.free_agents == ["f"] and inp.tau2.tolist() == [2.0] * C
    # as_of（DAYS[1]）已有 b 的 DNP 紀錄，視為已發生：剩 DAYS[2:] 5 天，f ＝ 5/7，k_W ＝ k* × (1 + 1.0 × f²)
    assert inp.week_tau2 == pytest.approx(np.full(C, 2.0 * (1 + (5 / 7) ** 2)))


def test_build_inputs_drops_unplayed_free_agents():
    week = LeagueWeek(2027, 3, DAYS[0], DAYS[-1], False)
    league = League("A", pd.DataFrame([{"team": t, "player_id": p, "name": p, "yahoo_positions": "PG", "slot": "PG"}
                                       for t, p in (("A", "a"), ("B", "b"))]))
    ids = ["a", "b", "f1", "f2"]
    proj = pd.DataFrame([dict.fromkeys(PROJECTION_COLUMNS, 1.0) | {"player_id": p, "position": "G", "adjusted": False}
                         for p in ids])
    values = pd.DataFrame({"player_id": ids, "per_game_rank": [1, 2, 3, 4]})
    players = pd.DataFrame({"player_id": ids, "display_name": ids, "current_team_id": "1", "position": "G",
                            "on_current_roster": True})
    schedule = pd.DataFrame({"season": 2027, "game_date": [DAYS[2]], "team_id": ["1"]})
    adjustments = pd.DataFrame({"return_date": [], "minutes": []})

    def free_agents(played):
        return weekly.build_inputs(week, DAYS[1], league, {"A": "B", "B": "A"}, proj, values, players, schedule,
                                   frame([]), adjustments, np.ones(C), 1.0, played=played).free_agents

    assert free_agents({"a", "f1"}) == ["f1"]
    assert free_agents(set()) == free_agents(None) == ["f1", "f2"]


def test_remaining_fraction_counts_days_not_yet_played():
    assert weekly.remaining_fraction(DAYS, BEFORE, False) == 1.0          # 週初（as_of 在本週之前）
    assert weekly.remaining_fraction(DAYS, DAYS[2], False) == 5 / 7       # as_of 當天還沒有逐場紀錄：算未發生
    assert weekly.remaining_fraction(DAYS, DAYS[2], True) == 4 / 7        # as_of 當天已有紀錄：算已發生
    assert weekly.remaining_fraction(DAYS, DAYS[5], True) == 1 / 7        # 最後一天開始前


def test_week_win_prob_uses_week_scale_but_categories_keep_k():
    per_game = {"a": stats(pts=12, reb=6), "b": stats(pts=10, reb=5)}
    narrow = make({"A": ["a"], "B": ["b"]}, per_game)
    wide = replace(narrow, week_tau2=np.full(C, 4.0))
    n, w = team(weekly.compute(narrow), "A"), team(weekly.compute(wide), "A")
    assert w.win_probs.tolist() == n.win_probs.tolist() and w.expected_wins == n.expected_wins  # 各類勝率、E 用 k*
    mine = weekly.Totals(np.zeros(S), 7 * per_game["a"], 0, 7)
    theirs = weekly.Totals(np.zeros(S), 7 * per_game["b"], 0, 7)
    assert w.win_prob_week == week_win_prob(weekly.category_probs(replace(narrow, tau2=np.full(C, 4.0)), mine, theirs))
    assert 0.5 < w.win_prob_week < n.win_prob_week  # k_W 較大：W 往 0.5 靠


def stream_league(free_agents: dict[str, np.ndarray], **kw) -> weekly.WeekInputs:
    mine, theirs = ["a0", "a1", "weak"], ["b0", "b1", "b2"]
    per_game = {p: stats(pts=10, reb=5) for p in mine + theirs} | {"weak": stats(pts=2, reb=1)} | free_agents
    return make({"A": mine, "B": theirs}, per_game, free_agents=sorted(free_agents), **kw)


def test_streams_rank_clearly_better_free_agent_first():
    inp = stream_league({"star": stats(pts=40, reb=15), "ok": stats(pts=15, reb=6), "bad": stats(pts=1)})
    out = team(weekly.compute(inp), "A").streams
    assert list(out.columns) == weekly.STREAM_COLUMNS
    assert out["add"].tolist() == ["star", "ok"]  # bad 的 ΔW ≤ 0 不列
    first = out.iloc[0]
    assert first["drop"] == "weak" and first["add_games"] == 7 and first["delta"] > out.iloc[1]["delta"] > 0
    assert first["gain_cat"] in ("pts", "reb") and first["loss_cat"] is None


def test_new_signing_cannot_play_on_as_of_day():
    scheduled = {d: {"a0", "a1", "weak", "b0", "b1", "b2"} for d in DAYS}
    scheduled[DAYS[3]].add("star")  # star 只有 as_of 當天有比賽
    inp = stream_league({"star": stats(pts=40, reb=15)}, as_of=DAYS[3], scheduled=scheduled)
    a = team(weekly.compute(inp), "A")
    assert a.streams.empty and "star" not in a.lineup[DAYS[3]]


def test_streams_keep_top_ten_by_delta():
    inp = stream_league({f"f{i:02d}": stats(pts=3 + i, reb=2) for i in range(15)}, tau2=50.0)
    out = team(weekly.compute(inp), "A").streams
    assert len(out) == weekly.STREAM_TOP and out["delta"].is_monotonic_decreasing
    assert out["add"].iloc[0] == "f14" and (out["delta"] > 0).all()


def test_injured_free_agent_counts_only_games_after_return():
    inp = stream_league({"star": stats(pts=40, reb=15)}, out_until={"star": DAYS[5]})
    out = team(weekly.compute(inp), "A").streams
    assert out["add_games"].tolist() == [2]


def test_stream_categories_keep_none_beside_names():
    inp = stream_league({"star": stats(pts=40, reb=15), "tov": stats(pts=15, reb=6, tov=6)}, tau2=50.0)
    out = team(weekly.compute(inp), "A").streams.set_index("add")
    assert out.loc["star", "loss_cat"] is None and out.loc["tov", "loss_cat"] == "tov"
    assert out["gain_cat"].map(lambda c: isinstance(c, str)).all()


def drop_league(free_agents: dict[str, np.ndarray], **kw) -> weekly.WeekInputs:
    # 我方有個「爛」球員：只丟掉他（不簽人）E 就會上升
    mine, theirs = ["a0", "a1", "a2", "bad"], ["b0", "b1", "b2", "b3"]
    per_game = ({p: stats(pts=10, reb=5, tov=1) for p in mine + theirs} | {"bad": stats(pts=1, tov=6)}
                | free_agents)
    return make({"A": mine, "B": theirs}, per_game, free_agents=sorted(free_agents), **kw)


def test_free_agent_without_remaining_games_is_never_listed():
    scheduled = {d: {"a0", "a1", "a2", "bad", "b0", "b1", "b2", "b3"} for d in DAYS}
    inp = drop_league({"idle": stats(pts=40, reb=15)}, scheduled=scheduled)
    assert team(weekly.compute(inp), "A").streams.empty


def test_gain_from_dropping_alone_is_not_credited_to_free_agent():
    inp = drop_league({"filler": stats(tov=1)})
    assert team(weekly.compute(inp), "A").streams.empty


def test_delta_is_best_signing_minus_best_move_without_signing():
    # ΔW ＝ W(簽 f 丟 p*) − max(W 不動, max_p W(只丟 p))；p* 使簽 f 後 W 最大（W 相同時 E 較高）
    inp = drop_league({"star": stats(pts=40, reb=15)}, tau2=30.0, week_tau2=60.0)  # W 用 k_W、其餘用 k*
    out = team(weekly.compute(inp), "A").streams
    assert out["add"].tolist() == ["star"]
    row = out.iloc[0]
    mine = inp.teams["A"]
    theirs = weekly.Totals(np.zeros(S), 7 * sum(inp.per_game[p] for p in inp.teams["B"]), 0, 28)

    def probs(starters, scale):  # 不到 10 人：每天全部先發
        return weekly.category_probs(replace(inp, tau2=np.full(C, scale)), weekly.Totals(
            np.zeros(S), 7 * sum(inp.per_game[p] for p in starters), 0, 7 * len(starters)), theirs)

    def key(starters):
        return week_win_prob(probs(starters, 60.0)), probs(starters, 30.0).sum()

    signed = {p: [q for q in mine if q != p] + ["star"] for p in mine}
    best = max(mine, key=lambda p: key(signed[p]))
    without = [mine] + [[q for q in mine if q != p] for p in mine]
    baseline = max(without, key=key)
    assert key(baseline)[0] > key(without[0])[0]  # 只丟 bad 就比不動好
    change = probs(signed[best], 30.0) - probs(baseline, 30.0)
    assert row["drop"] == best
    assert row["delta"] == pytest.approx(key(signed[best])[0] - key(baseline)[0])
    assert row["gain_cat"] == CATEGORIES[int(change.argmax())]
    assert row["loss_cat"] == (CATEGORIES[int(change.argmin())] if change.min() < 0 else None)


def test_free_agent_cut_by_rough_step_is_not_listed(monkeypatch):
    monkeypatch.setattr(weekly, "STREAM_SHORTLIST", 1)
    inp = stream_league({"star": stats(pts=40, reb=15), "ok": stats(pts=15, reb=6)})
    assert team(weekly.compute(inp), "A").streams["add"].tolist() == ["star"]


def test_locked_week_has_no_streams():
    # 我方穩贏 6 類、W ＝ 1：shooter 能把 tpm 從 50% 拉高（E 上升），但 W 不會再變高，不列
    mine = ["a0", "a1", "a2"]
    per_game = {p: stats(pts=20, reb=20, ast=20, stl=20, blk=20, dd=20) for p in mine} | {
        "b0": stats(), "shooter": stats(tpm=5, tpa=10)}
    inp = make({"A": mine, "B": ["b0"]}, per_game, free_agents=["shooter"])
    a = team(weekly.compute(inp), "A")
    assert a.win_prob_week == 1.0 and a.streams.empty


def test_stream_below_minimum_delta_is_not_listed(monkeypatch):
    # ΔW 為正但低於 STREAM_MIN_DELTA 的自由球員不列
    inp = stream_league({"star": stats(pts=40, reb=15), "ok": stats(pts=15, reb=6)})
    out = team(weekly.compute(inp), "A").streams
    assert out["add"].tolist() == ["star", "ok"]
    ok_delta = out.iloc[1]["delta"]
    assert 0 < ok_delta < out.iloc[0]["delta"]
    monkeypatch.setattr(weekly, "STREAM_MIN_DELTA", ok_delta + 1e-9)
    assert team(weekly.compute(inp), "A").streams["add"].tolist() == ["star"]


def test_stream_delta_exactly_at_minimum_is_kept(monkeypatch):
    # ΔW 是兩個已四捨五入的 W 相減：0.051 − 0.05 ＝ 0.000999…（浮點），須再四捨五入，剛好等於門檻時才不會被排除
    assert 0.051 - 0.05 < 0.001
    inp = stream_league({"star": stats(pts=40, reb=15)})
    pts = STAT_COLUMNS.index("pts")
    real = weekly.objective
    monkeypatch.setattr(weekly, "objective", lambda i, a, b: (0.051 if a.future[pts] > 300 else 0.05, real(i, a, b)[1]))
    out = team(weekly.compute(inp), "A").streams
    assert out["add"].tolist() == ["star"] and out.iloc[0]["delta"] == 0.001


def test_score_replaces_actual_before_as_of():
    # A 前兩天的 ESPN 實際 pts 合計 10，Yahoo 比分 pts 50 → A 的 actual pts ＝ 50 ＋ as_of 當天已打的 7
    actual = {DAYS[0]: {"a": stats(pts=5)}, DAYS[1]: {"a": stats(pts=5)}, DAYS[2]: {"a": stats(pts=7)}}
    inp = make({"A": ["a"], "B": ["b"]}, {"a": stats(pts=20), "b": stats(pts=20)}, as_of=DAYS[2], actual=actual,
               scores={"A": stats(pts=50)})
    pts = STAT_COLUMNS.index("pts")
    a, b = team(weekly.compute(inp), "A"), team(weekly.compute(inp), "B")
    assert a.actual[pts] == 57 and a.projected[pts] == 57 + 4 * 20
    assert (a.played, a.remaining) == (3, 4)  # 已發生的場次仍依推算陣容計數（只供顯示）
    assert b.actual[pts] == 0
    # 對手視角看 A 也用同一份比分
    p = CATEGORIES.index("pts")
    assert b.win_probs[p] == pytest.approx(1 - a.win_probs[p])


def test_open_day_gets_recommendation_before_lock():
    mine = [f"a{i}" for i in range(10)] + ["tov"]
    theirs = [f"b{i}" for i in range(10)]
    per_game = {p: stats(pts=10, tov=1) for p in mine + theirs} | {"tov": stats(tov=10)}
    rank = {"tov": 0.0} | {p: float(i + 1) for i, p in enumerate(mine[:-1] + theirs)}
    inp = make({"A": mine, "B": theirs}, per_game, as_of=DAYS[0], open_from=DAYS[0], rank=rank, tau2=4.0)
    a = team(weekly.compute(inp), "A")
    assert a.recommended and all(a.lineup[d]["tov"] == "BN" for d in DAYS)  # as_of 當天未鎖定：也依目標函數


def test_locked_as_of_uses_yahoo_slots_when_available():
    per_game = {p: stats(pts=10) for p in ("p", "q", "b")}
    locked = {"A": {"p": "BN", "q": "PG"}}
    inp = make({"A": ["p", "q"], "B": ["b"]}, per_game, as_of=DAYS[2], open_from=DAYS[3], locked_slots=locked)
    a = team(weekly.compute(inp), "A")
    assert a.lineup[DAYS[2]] == {"p": "BN", "q": "PG"}
    assert a.remaining == 1 + 4 * 2
    assert "BN" not in a.lineup[DAYS[3]].values()
    unlocked = team(weekly.compute(replace(inp, locked_slots={})), "A")
    assert "BN" not in unlocked.lineup[DAYS[2]].values()  # 沒有 Yahoo 格位時依價值


def bench_league(**kw) -> weekly.WeekInputs:
    """兩隊各有一位只會失誤的 tov；tov 只有 DAYS[4]、DAYS[5] 有比賽。讓他坐板凳 TO 從必輸變成五五波。"""
    per_game = {p: stats(pts=10, reb=5, tov=1) for p in ("a", "b")} | {"ta": stats(tov=10), "tb": stats(tov=10)}
    scheduled = {d: {"a", "b"} | ({"ta", "tb"} if d in (DAYS[4], DAYS[5]) else set()) for d in DAYS}
    return make({"A": ["a", "ta"], "B": ["b", "tb"]}, per_game, as_of=DAYS[3], scheduled=scheduled, **kw)


def test_bench_only_for_my_team():
    inp = bench_league(my_team="A")
    a, b = team(weekly.compute(inp), "A"), team(weekly.compute(inp), "B")
    assert a.lineup[DAYS[4]]["ta"] == "BN" and a.bench_gain
    assert b.lineup[DAYS[4]]["tb"] != "BN" and b.lineup[DAYS[5]]["tb"] != "BN" and not b.bench_gain
    plain = team(weekly.compute(bench_league()), "A")  # 沒有指定我隊：不做坐板凳搜尋
    assert plain.lineup[DAYS[4]]["ta"] != "BN" and not plain.bench_gain


def test_bench_gain_recorded_per_day(monkeypatch):
    inp = bench_league(my_team="A")
    a = team(weekly.compute(inp), "A")
    # DAYS[4] 坐板凳：TO 從必輸變五五波，相對於兩天都上場（DAYS[5] 仍依價值上場）
    # as_of（DAYS[3]）之前沒有實際紀錄：a、b 各打 DAYS[3:] 4 場
    theirs = weekly.Totals(np.zeros(S), 4 * inp.per_game["b"] + 2 * inp.per_game["tb"], 0, 6)

    def w(days_out):
        future = 4 * inp.per_game["a"] + (2 - days_out) * inp.per_game["ta"]
        return weekly.objective(inp, weekly.Totals(np.zeros(S), future, 0, 4 + 2 - days_out), theirs)[0]

    gain = w(1) - w(0)
    assert a.bench_gain == {DAYS[4]: {"ta": pytest.approx(gain)}} and gain >= weekly.BENCH_MIN_GAIN
    # DAYS[5] 再坐板凳只多一點點（< 1%）：照能上盡上
    assert 0 < w(2) - w(1) < weekly.BENCH_MIN_GAIN and a.lineup[DAYS[5]]["ta"] != "BN"
    assert a.win_prob_week == pytest.approx(w(1))
    # 門檻邊界：增量剛好等於門檻仍採用，高於增量就不坐
    monkeypatch.setattr(weekly, "BENCH_MIN_GAIN", a.bench_gain[DAYS[4]]["ta"])
    assert team(weekly.compute(inp), "A").lineup[DAYS[4]]["ta"] == "BN"
    monkeypatch.setattr(weekly, "BENCH_MIN_GAIN", gain + 1e-9)
    a = team(weekly.compute(inp), "A")
    assert not a.bench_gain and a.lineup[DAYS[4]]["ta"] != "BN"


def test_unavailable_team_has_no_win_prob_lineup_recommendation_or_streams():
    reason = "Yahoo 對戰比分抓取失敗：需要人工登入"
    inp = stream_league({"star": stats(pts=40, reb=15)}, as_of=DAYS[2], my_team="A",
                        unavailable={"A": reason, "B": reason})
    for name, opp in (("A", "B"), ("B", "A")):
        t = team(weekly.compute(inp), name)
        assert t.opponent == opp and t.unavailable_reason == reason and not t.recommended
        assert t.win_prob_week is None and t.win_probs is None and t.expected_wins is None
        assert t.streams.empty and not t.bench_gain
    a = team(weekly.compute(inp), "A")
    assert "BN" not in a.lineup[DAYS[3]].values()  # 依價值排：不到 10 人全部上場
