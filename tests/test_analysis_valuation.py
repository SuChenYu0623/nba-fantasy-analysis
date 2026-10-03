import numpy as np
import pandas as pd
import pytest

from analysis import valuation as va
from analysis.categories import CATEGORIES

STATS = ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov", "dd_rate")


def proj(n=200, seed=0):
    rng = np.random.default_rng(seed)
    df = pd.DataFrame({"player_id": [f"p{i:03d}" for i in range(n)], "games": 70.0})
    for c in STATS:
        df[c] = rng.uniform(0.5, 10.0, n)
    df["fgm"] = df["fga"] * rng.uniform(0.4, 0.55, n)
    df["ftm"] = df["fta"] * rng.uniform(0.6, 0.9, n)
    df["tpm"] = df["tpa"] * rng.uniform(0.3, 0.4, n)
    df["dd_rate"] = rng.uniform(0, 0.5, n)
    return df


def test_weekly_expectation_scales_by_games():
    p = proj(3)
    wk = va.weekly_expectation(p, weeks=25)
    assert wk.loc["p000", "pts"] == pytest.approx(p.loc[0, "pts"] * 70 / 25)


def test_zero_attempt_player_has_zero_pct_contribution():
    p = proj(3)
    p.loc[0, ["fta", "ftm"]] = 0.0
    wk = va.weekly_expectation(p, 25)
    x = va.contributions(wk, wk.index)
    assert x.loc["p000", "ft_pct"] == 0.0
    assert np.isfinite(x.to_numpy()).all()


def test_turnovers_are_negative():
    wk = va.weekly_expectation(proj(3), 25)
    x = va.contributions(wk, wk.index)
    assert (x["tov"] < 0).all()


def test_volume_weighted_pct_direction():
    p = proj(3)
    p.loc[0, ["fta", "ftm"]] = [10.0, 6.0]  # 60%、大量
    p.loc[1, ["fta", "ftm"]] = [1.0, 0.6]   # 60%、少量
    p.loc[2, ["fta", "ftm"]] = [5.0, 4.5]   # 90%
    wk = va.weekly_expectation(p, 25)
    x = va.contributions(wk, wk.index)
    assert x.loc["p000", "ft_pct"] < x.loc["p001", "ft_pct"] < 0 < x.loc["p002", "ft_pct"]


def test_g_equals_z_when_tau_zero_and_tau_shrinks_weight():
    wk = va.weekly_expectation(proj(50), 25)
    x = va.contributions(wk, wk.index)
    z = va.category_scores(x, wk.index)
    g0 = va.category_scores(x, wk.index, {c: 0.0 for c in CATEGORIES})
    pd.testing.assert_frame_equal(z, g0)
    big = {c: 0.0 for c in CATEGORIES} | {"stl": 1e6}
    g = va.category_scores(x, wk.index, big)
    assert g["stl"].abs().max() < z["stl"].abs().max()


def test_auction_dollars_integrity():
    values = va.value_players(proj(), 25, "z")
    va.check_dollars(values)
    assert values["dollars"].sum() == pytest.approx(2400)
    assert (values["dollars"] >= 1).sum() == 156
    assert (values.loc[values["rank"] > 156, "dollars"] == 0).all()
    assert values["dollars"].is_monotonic_decreasing
    assert list(values.columns) == va.VALUE_COLUMNS


def test_check_dollars_rejects_bad_totals():
    values = va.value_players(proj(), 25, "z")
    values.loc[0, "dollars"] += 5
    with pytest.raises(ValueError, match="2400"):
        va.check_dollars(values)


def test_ties_break_by_player_id():
    p = proj(200)
    p.loc[1, STATS] = p.loc[0, STATS].to_numpy()
    values = va.value_players(p, 25, "z").set_index("player_id")
    assert values.loc["p000", "rank"] == values.loc["p001", "rank"] - 1


def test_g_requires_tau():
    with pytest.raises(ValueError, match="tau2"):
        va.value_players(proj(), 25, "g")


def test_weekly_variance():
    rows = []
    for w in range(1, 21):
        rows.append({"season": 2025, "week_num": w, "player_id": "a", "games_played": 3,
                     "fgm": 10, "fga": 20, "ftm": 5, "fta": 5, "tpm": 2, "tpa": 6,
                     "pts": 20 if w % 2 else 40, "reb": 10, "ast": 5, "stl": 2, "blk": 1, "tov": 3, "dd": 1})
    rows.append({**rows[0], "player_id": "short", "week_num": 1})
    tau2 = va.weekly_variance(pd.DataFrame(rows))
    assert set(tau2) == set(CATEGORIES)
    assert tau2["pts"] == pytest.approx(pd.Series([20, 40] * 10).var(ddof=1))
    assert tau2["reb"] == 0.0
    assert tau2["fg_pct"] == pytest.approx(0.0)


def test_pool_non_convergence_raises(monkeypatch):
    p = proj()
    monkeypatch.setattr(va, "MAX_POOL_ITERATIONS", 1)
    with pytest.raises(ValueError, match="did not converge"):
        va.value_players(p, 25, "z")


def test_per_game_value_ignores_games():
    p = proj(200)
    p.loc[1, list(STATS)] = p.loc[0, list(STATS)].to_numpy()
    p.loc[1, "games"] = 35.0
    values = va.add_per_game(va.value_players(p, 25, "z"), p, 25, "z").set_index("player_id")
    assert values.loc["p000", "per_game_total"] == values.loc["p001", "per_game_total"]
    assert values.loc["p001", "per_game_rank"] == values.loc["p000", "per_game_rank"] + 1
    assert values.loc["p000", "rank"] != values.loc["p001", "rank"]


def test_per_game_value_is_one_game_per_week():
    p = proj(200)
    p["games"] = np.linspace(0, 82, 200)
    values = va.add_per_game(va.value_players(p, 25, "z"), p, 25, "z")
    assert list(values.columns) == [*va.VALUE_COLUMNS, "per_game_total", "per_game_rank"]
    one = va.value_players(p.assign(games=1.0), 1, "z").set_index("player_id")
    by_id = values.set_index("player_id")
    pd.testing.assert_series_equal(by_id["per_game_total"], one["total"].reindex(by_id.index), check_names=False)
    assert sorted(values["per_game_rank"]) == list(range(1, 201))


def test_zero_games_star_keeps_per_game_rank():
    p = proj(200)
    p.loc[0, ["pts", "reb", "ast", "stl", "blk"]] = 30.0
    p.loc[0, "games"] = 0.0
    tau2 = dict.fromkeys(CATEGORIES, 1.0)
    values = va.add_per_game(va.value_players(p, 25, "g", tau2), p, 25, "g", tau2).set_index("player_id")
    assert values.loc["p000", "rank"] > 156 and values.loc["p000", "dollars"] == 0
    assert values.loc["p000", "per_game_rank"] == 1
