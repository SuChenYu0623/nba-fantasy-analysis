import json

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


def _old_auction_dollars(total_sorted, spots=156, budget=2400):
    """2026-10-04 之前的公式（替補線固定在第 spots 名），用來確認 δ ＝ 0 時結果不變。"""
    total = total_sorted.to_numpy(dtype=float)
    var = np.clip(total[:spots] - total[spots - 1], 0, None)
    dollars = np.zeros(len(total))
    extra = budget - spots
    dollars[:spots] = 1 + (var / var.sum() * extra if var.sum() > 0 else extra / spots)
    return dollars


def test_zero_delta_matches_previous_formula():
    total = va.value_players(proj(), 25, "z")["total"]
    np.testing.assert_array_equal(va.auction_dollars(total, delta=0.0), _old_auction_dollars(total))


def test_replacement_band_hand_example():
    # 第 4 名 4.5、δ ＝ 0.5：替補線 5.0、同級下限 4.0；超過替補線的 5、2 分攤 11 − 4 ＝ 7
    total = pd.Series([10.0, 7.0, 5.0, 4.5, 4.2, 3.0])
    dollars = va.auction_dollars(total, spots=4, budget=11, delta=0.5)
    np.testing.assert_allclose(dollars, [6.0, 3.0, 1.0, 1.0, 1.0, 0.0])
    assert dollars[:4].sum() == pytest.approx(11)


def test_band_boundaries_are_inclusive():
    # 剛好等於替補線 L（5.0）與同級下限（4.0）的人都是 $1
    total = pd.Series([10.0, 5.0, 4.5, 4.5, 4.0, 3.999])
    dollars = va.auction_dollars(total, spots=3, budget=8, delta=0.5)
    np.testing.assert_allclose(dollars, [6.0, 1.0, 1.0, 1.0, 1.0, 0.0])


def test_delta_wider_than_spread_splits_extra_evenly():
    # 沒有人高於替補線：前 spots 名平分 budget − spots，不除以 0
    dollars = va.auction_dollars(pd.Series([3.0, 2.0, 1.0, 0.0]), spots=2, budget=6, delta=5.0)
    np.testing.assert_allclose(dollars, [3.0, 3.0, 1.0, 1.0])


@pytest.mark.parametrize("delta", [-0.1, float("nan"), float("inf")])
def test_auction_dollars_rejects_bad_delta(delta):
    with pytest.raises(ValueError, match="non-negative"):
        va.auction_dollars(pd.Series([3.0, 2.0, 1.0]), spots=2, budget=4, delta=delta)


def test_value_players_with_delta_pays_band_beyond_spots():
    values = va.value_players(proj(), 25, "z", replacement_delta=0.8)
    va.check_dollars(values)
    top = values[values["rank"] <= 156]
    assert top["dollars"].sum() == pytest.approx(2400)
    assert (top["dollars"] >= 1).all()
    v_n = values.loc[values["rank"] == 156, "total"].iloc[0]
    band = values[(values["total"] >= v_n - 0.8) & (values["total"] <= v_n + 0.8)]
    assert (band["dollars"] == 1.0).all() and (band["rank"] > 156).any()
    assert (values.loc[values["total"] < v_n - 0.8, "dollars"] == 0).all()
    assert values["dollars"].is_monotonic_decreasing
    plain = va.value_players(proj(), 25, "z")
    assert values["dollars"].iloc[0] > plain["dollars"].iloc[0]
    pd.testing.assert_series_equal(values["total"], plain["total"])


def test_check_dollars_rules():
    values = va.value_players(proj(), 25, "z", replacement_delta=0.8)
    below = values["rank"] > 156
    bad = values.copy()
    bad.loc[bad.index[below][0], "dollars"] = 0.5
    with pytest.raises(ValueError, match="\\$0 or \\$1"):
        va.check_dollars(bad)
    bad = values.copy()
    shift = bad.loc[155, "dollars"] - 0.5  # 第 156 名降到 $0.5，差額給第 1 名：加總仍為 2400
    bad.loc[155, "dollars"] = 0.5
    bad.loc[0, "dollars"] += shift
    with pytest.raises(ValueError, match=">= \\$1"):
        va.check_dollars(bad)


def test_load_replacement_delta(tmp_path):
    path = tmp_path / "params.json"
    path.write_text(json.dumps({"valuation": {"method": "g"}}))
    assert va.load_replacement_delta(path) is None
    path.write_text(json.dumps({"valuation": {"method": "g", "replacement_delta": 0.8}}))
    assert va.load_replacement_delta(path) == 0.8
    path.write_text(json.dumps({"valuation": {"method": "g", "replacement_delta": 0}}))
    assert va.load_replacement_delta(path) == 0.0
    for bad in (-0.1, "x", None, "NaN"):
        path.write_text(json.dumps({"valuation": {"method": "g", "replacement_delta": bad}}))
        with pytest.raises(ValueError, match="params.json is invalid"):
            va.load_replacement_delta(path)
