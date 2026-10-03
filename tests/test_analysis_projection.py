from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import projection as pj
from tests.analysis_support import frame, game

OPEN = date(2025, 10, 21)
PARAMS = pj.ProjectionParams(decay=1.0, shrink_target="league", minutes_basis="season", age_adjust=False)


def games_for(pid, season, n, start, **kw):
    return [game(pid, start + timedelta(days=i), season, **kw) for i in range(n)]


def test_grid_has_64_combinations():
    grid = pj.projection_grid()
    assert len(grid) == 64
    assert len(set(grid)) == 64


def test_training_window_rejects_leak():
    df = frame(games_for("a", 2025, 3, date(2025, 1, 1)) + [game("a", OPEN, 2025)])
    with pytest.raises(ValueError, match="before as_of"):
        pj.training_window(df, 2026, OPEN)


def test_training_window_keeps_two_prior_seasons():
    df = frame(
        games_for("a", 2023, 2, date(2023, 1, 1)) + games_for("a", 2024, 2, date(2024, 1, 1))
        + games_for("a", 2025, 2, date(2025, 1, 1)) + games_for("a", 2026, 2, date(2026, 1, 1))
    )
    assert sorted(pj.training_window(df, 2026, OPEN)["season"].unique()) == [2024, 2025]


def test_time_weights():
    w = pj.time_weights(pd.Series([OPEN - timedelta(days=365), OPEN - timedelta(days=730)]), OPEN, 0.5)
    np.testing.assert_allclose(w, [0.5, 0.25])


def test_position_group():
    assert [pj.position_group(p) for p in ("G", "PG", "F", "SF", "C", "G-F", "F-C", "")] == ["G", "G", "F", "F", "C", "G", "F", "league"]


def test_primary_position_is_mode():
    df = frame([game("a", date(2025, 1, i), 2025, position=p) for i, p in enumerate(["G", "F", "F", ""], start=1)])
    assert pj.primary_positions(df).to_dict() == {"a": "F"}


def test_poisson_k_matches_hand_calculation():
    # 兩組球員各 2 人，曝光 1000，真實率 0.1 與 0.5 → m=0.3，v=0.04，抽樣項=4*0.3/4000=0.0003
    k = pj.poisson_k([100, 100, 500, 500], [1000, 1000, 1000, 1000])
    assert k == pytest.approx(0.3 / (0.04 - 0.0003))


def test_k_is_max_when_no_true_spread():
    assert pj.poisson_k([100, 100, 100], [1000, 1000, 1000]) == pj.K_MAX
    assert pj.binomial_k([50, 50, 50], [100, 100, 100]) == pj.K_MAX


def test_zero_exposure_players_get_target():
    out = pj.shrink([0.0, 10.0], [0.0, 100.0], k=50.0, target=[0.2, 0.2])
    np.testing.assert_allclose(out, [0.2, (10 + 50 * 0.2) / 150])
    assert np.isfinite(out).all()


def test_shrink_targets_by_position():
    made, exposure = np.array([10.0, 30.0, 50.0]), np.array([100.0, 100.0, 100.0])
    groups = np.array(["G", "G", "C"])
    np.testing.assert_allclose(pj.shrink_targets(made, exposure, groups, "position"), [0.2, 0.2, 0.5])
    np.testing.assert_allclose(pj.shrink_targets(made, exposure, groups, "league"), [0.3, 0.3, 0.3])


def test_age_on_and_bins():
    assert pj.age_on(date(2000, 2, 2), 2026) == 25
    assert pj.age_on(date(2000, 2, 1), 2026) == 26
    assert [pj.age_bin(a) for a in (20, 23, 26, 29, 32, 35)] == ["<=22", "23-24", "25-27", "28-30", "31-33", ">=34"]


def test_age_curve_from_consecutive_seasons():
    rows = games_for("young", 2024, 20, date(2024, 1, 1), minutes=30, pts=10) + games_for("young", 2025, 20, date(2025, 1, 1), minutes=30, pts=13)
    bios = pd.DataFrame({"player_id": ["young"], "birth_date": [date(2003, 1, 1)]})  # 2024-02-01 時 21 歲
    curve = pj.age_curve(frame(rows), bios)
    assert curve["<=22"]["r_pts"] == pytest.approx(3 / 30)


def test_base_minutes_bases():
    rows = games_for("a", 2025, 30, date(2025, 1, 1), minutes=20) + games_for("a", 2025, 20, date(2025, 2, 1), minutes=40)
    df = frame(rows)
    assert pj.base_minutes(df, "season")["a"] == pytest.approx((30 * 20 + 20 * 40) / 50)
    assert pj.base_minutes(df, "last20")["a"] == pytest.approx(40)
    assert pj.base_minutes(df, "last40")["a"] == pytest.approx((20 * 20 + 20 * 40) / 40)
    assert pj.base_minutes(df, "blend20")["a"] == pytest.approx(0.5 * 28 + 0.5 * 40)


def test_projected_games_shrinks_toward_rotation_mean():
    rows = games_for("iron", 2025, 82, date(2024, 10, 22), minutes=30) + games_for("hurt", 2025, 41, date(2024, 10, 22), minutes=30)
    games, mu = pj.projected_games(frame(rows), 2026, decay=1.0, k=82)
    assert mu == pytest.approx((82 + 41) / (2 * 82))
    assert games["iron"] == pytest.approx((82 + 82 * mu) / (82 + 82) * 82)
    assert games["iron"] > games["hurt"]


def _league():
    rows = []
    for i in range(10):
        rows += games_for(f"g{i}", 2025, 40, date(2024, 11, 1), minutes=30, position="G", pts=10 + i, ast=5, fga=10, fgm=4 + i % 3, fta=4, ftm=3)
        rows += games_for(f"c{i}", 2025, 40, date(2024, 11, 1), minutes=30, position="C", pts=8, reb=10 + i % 4, blk=2, fga=8, fgm=5, fta=4, ftm=2)
    return frame(rows)


def test_project_outputs_columns_and_finite_values():
    out = pj.project(_league(), pd.DataFrame(columns=["player_id", "birth_date"]), OPEN, 2026, PARAMS)
    assert list(out.columns) == pj.PROJECTION_COLUMNS
    assert len(out) == 20
    numeric = out.drop(columns=["player_id", "position", "adjusted"])
    assert np.isfinite(numeric.to_numpy(dtype=float)).all()
    g0 = out.set_index("player_id").loc["g0"]
    assert g0["minutes"] == pytest.approx(30)
    assert 0 < g0["fgm"] < g0["fga"]


def test_rookie_from_adjustment_gets_target_rates():
    adj = pd.DataFrame({"season": [2026], "player_id": ["rookie"], "minutes": [20.0], "games": [np.nan]})
    params = pj.ProjectionParams(1.0, "league", "season", False)
    out = pj.project(_league(), pd.DataFrame(columns=["player_id", "birth_date"]), OPEN, 2026, params, adj).set_index("player_id")
    league = _league()
    league_pts_per_min = league["pts"].sum() / league["minutes"].sum()
    assert out.loc["rookie", "adjusted"]
    assert out.loc["rookie", "minutes"] == 20
    assert out.loc["rookie", "pts"] == pytest.approx(league_pts_per_min * 20)


def test_adjustment_overrides_minutes_and_games():
    adj = pd.DataFrame({"season": [2026], "player_id": ["g1"], "minutes": [10.0], "games": [50.0]})
    out = pj.project(_league(), pd.DataFrame(columns=["player_id", "birth_date"]), OPEN, 2026, PARAMS, adj).set_index("player_id")
    assert (out.loc["g1", "minutes"], out.loc["g1", "games"], out.loc["g1", "adjusted"]) == (10.0, 50.0, True)
    assert not out.loc["g2", "adjusted"]


def test_dd_rate_reflects_scaled_games():
    rows = games_for("dd", 2025, 20, date(2024, 11, 1), minutes=30, position="C", pts=12, reb=12)
    rows += games_for("no", 2025, 20, date(2024, 11, 1), minutes=30, position="C", pts=12, reb=4)
    out = pj.project(frame(rows), pd.DataFrame(columns=["player_id", "birth_date"]), OPEN, 2026, PARAMS).set_index("player_id")
    assert out.loc["dd", "dd_rate"] > out.loc["no", "dd_rate"]
    assert 0 <= out.loc["no", "dd_rate"] <= 1


def test_shrinkage_strengths_cover_all_stats():
    train = pj.training_window(_league(), 2026, OPEN)
    k = pj.shrinkage_strengths(train, pj.time_weights(train["game_date"], OPEN, 1.0))
    assert set(k) == {f"r_{s}" for s in pj.RATE_STATS} | {f"p_{p}" for p in pj.PCT_STATS} | {"dd"}


def test_effective_sample_size():
    df = frame([game("a", date(2025, 1, 1), 2025, minutes=30, pts=10), game("a", date(2025, 1, 2), 2025, minutes=30, pts=20)])
    made, n = pj._effective(df, np.array([1.0, 0.5]), "pts", "minutes", pd.Index(["a", "ghost"]))
    assert n["a"] == pytest.approx(54.0)
    assert made["a"] / n["a"] == pytest.approx((10 + 0.5 * 20) / 45)  # 加權效率不變
    assert (made["ghost"], n["ghost"]) == (0.0, 0.0)


def test_effective_sample_is_scale_invariant():
    df = frame([game("a", date(2025, 1, i), 2025, minutes=20 + i, pts=i) for i in range(1, 6)])
    w = np.array([1.0, 0.8, 0.6, 0.4, 0.2])
    index = pd.Index(["a"])
    m1, n1 = pj._effective(df, w, "pts", "minutes", index)
    m2, n2 = pj._effective(df, 0.37 * w, "pts", "minutes", index)
    np.testing.assert_allclose(m1, m2)
    np.testing.assert_allclose(n1, n2)


def test_project_is_invariant_to_weight_scale(monkeypatch):
    params = pj.ProjectionParams(0.5, "position", "season", False)
    bios = pd.DataFrame(columns=["player_id", "birth_date"])
    base = pj.project(_league(), bios, OPEN, 2026, params)
    original = pj.time_weights
    monkeypatch.setattr(pj, "time_weights", lambda dates, as_of, decay: 0.37 * original(dates, as_of, decay))
    scaled = pj.project(_league(), bios, OPEN, 2026, params)
    pd.testing.assert_frame_equal(base, scaled, rtol=1e-9)


def test_centered_k_uses_within_group_spread():
    made, exposure = [80, 120, 480, 520], [1000] * 4
    center = [0.1, 0.1, 0.5, 0.5]
    # v = 0.02^2 = 0.0004，抽樣項 = 1.2 / 4000 = 0.0003，τ² = 0.0001，m̄ = 0.3
    assert pj.poisson_k(made, exposure, center) == pytest.approx(0.3 / 0.0001)
    assert pj.poisson_k(made, exposure, center) > pj.poisson_k(made, exposure)
    # binomial：抽樣項 = (2 * 0.09 + 2 * 0.25) / 4000 = 0.00017，τ² = 0.00023
    assert pj.binomial_k(made, exposure, center) == pytest.approx(0.3 * 0.7 / (0.0004 - 0.00017) - 1)


def test_age_adjust_moves_rate_by_curve_delta():
    rows = games_for("young", 2024, 20, date(2024, 1, 1), minutes=30, pts=10) + games_for("young", 2025, 20, date(2025, 1, 1), minutes=30, pts=13)
    rows += games_for("other", 2024, 20, date(2024, 1, 1), minutes=30, pts=8) + games_for("other", 2025, 20, date(2025, 1, 1), minutes=30, pts=8)
    df = frame(rows)
    bios = pd.DataFrame({"player_id": ["young"], "birth_date": [date(2003, 1, 1)]})  # 2025-02-01 時 22 歲 → "<=22"
    off = pj.project(df, bios, OPEN, 2026, PARAMS).set_index("player_id")
    on = pj.project(df, bios, OPEN, 2026, pj.ProjectionParams(1.0, "league", "season", True)).set_index("player_id")
    assert on.loc["young", "pts"] - off.loc["young", "pts"] == pytest.approx(3 / 30 * 30)
    assert on.loc["other", "pts"] == pytest.approx(off.loc["other", "pts"])


def test_dd_keeps_minutes_variation_at_own_average_minutes():
    # 20/40 分鐘交替、每分鐘效率相同；只有 40 分鐘那幾場是雙十。以自己的平均 30 分鐘預測時，雙十率應維持原始的 0.5。
    rows = []
    for i in range(20):
        mins = 40 if i % 2 else 20
        rows.append(game("v", date(2025, 1, 1) + timedelta(days=i), 2025, minutes=mins, pts=mins // 2, reb=mins // 4))
    df = frame(rows)
    index = pd.Index(["v"])
    made, n = pj._dd_inputs(df, np.ones(len(df)), pd.Series([30.0], index=index))
    assert made["v"] / n["v"] == pytest.approx(0.5)


PRIOR_PARAMS = pj.ProjectionParams(decay=0.5, shrink_target="position", minutes_basis="season", age_adjust=False)
PRIOR_AS_OF = date(2026, 10, 20)
NO_BIOS = pd.DataFrame(columns=["player_id", "birth_date"])


def _prior_games():
    rows = []
    for i in range(30):
        d = date(2025, 11, 1) + timedelta(days=i)
        rows.append(game("1", d, 2026, minutes=30, position="G", pts=20 + i % 5, fga=15, fgm=7, fta=4, ftm=3,
                         tpa=5, tpm=2, reb=4, ast=6, stl=1, tov=2))
        rows.append(game("2", d, 2026, minutes=32, position="C", pts=14, fga=10, fgm=6, fta=4, ftm=2,
                         reb=11 + i % 3, ast=2, stl=1, blk=2, tov=2, dd=1))
        rows.append(game("3", d, 2026, minutes=10 + i % 10, position="F", pts=6, fga=5, fgm=2, fta=1, ftm=1,
                         tpa=2, tpm=1, reb=3, ast=1, tov=1))
    return frame(rows)


def _prior_with_rookie():
    adj = pd.DataFrame([{"season": 2027, "player_id": "9", "minutes": 20.0, "games": 60.0}])
    return pj.project_with_prior(_prior_games(), NO_BIOS, PRIOR_AS_OF, 2027, PRIOR_PARAMS, adj)


def test_project_with_prior_matches_project():
    games = _prior_games()
    proj, _ = pj.project_with_prior(games, NO_BIOS, PRIOR_AS_OF, 2027, PRIOR_PARAMS)
    pd.testing.assert_frame_equal(proj, pj.project(games, NO_BIOS, PRIOR_AS_OF, 2027, PRIOR_PARAMS))


def test_prior_has_every_key_for_players_and_targets():
    _, prior = _prior_with_rookie()
    assert list(prior.columns) == pj.PRIOR_COLUMNS
    assert not prior.duplicated(["player_id", "key"]).any()
    for pid in ("1", "2", "3", "9"):
        assert set(prior.loc[prior["player_id"] == pid, "key"]) == set(pj.PRIOR_KEYS) | {"minutes", "avail"}
    for group in pj.TARGET_GROUPS:
        keys = prior.loc[prior["player_id"] == pj.TARGET_PREFIX + group, "key"]
        assert set(keys) == set(pj.PRIOR_KEYS) | {"avail"}


def test_player_without_history_gets_league_target_and_k():
    proj, prior = _prior_with_rookie()
    p = prior.set_index(["player_id", "key"])
    league = pj.TARGET_PREFIX + "league"
    for key in pj.PRIOR_KEYS:
        assert p.loc[("9", key), "value"] == pytest.approx(p.loc[(league, key), "value"])
        assert p.loc[("9", key), "strength"] == pytest.approx(p.loc[(league, key), "strength"])
    assert p.loc[("9", "minutes"), "value"] == 20.0
    assert np.isnan(p.loc[("9", "minutes"), "strength"])
    assert p.loc[("9", "avail"), "value"] == pytest.approx(60 / 82)
    dd = proj.set_index("player_id")["dd_rate"]
    assert p.loc[("1", "dd"), "value"] == pytest.approx(dd["1"])


def test_prior_strength_adds_exposure_and_targets_differ_by_group():
    _, prior = _prior_with_rookie()
    p = prior.set_index(["player_id", "key"])
    assert p.loc[("1", "r_pts"), "strength"] > p.loc[(pj.TARGET_PREFIX + "G", "r_pts"), "strength"]
    assert p.loc[(pj.TARGET_PREFIX + "C", "r_reb"), "value"] > p.loc[(pj.TARGET_PREFIX + "G", "r_reb"), "value"]


def test_group_targets_league_mode_is_flat():
    t = pj.group_targets([10, 30], [100, 100], np.array(["G", "C"]), "league")
    assert t == {"G": 0.2, "F": 0.2, "C": 0.2, "league": 0.2}
    with pytest.raises(ValueError, match="unknown shrink target"):
        pj.group_targets([1], [1], np.array(["G"]), "team")


def test_age_adjusted_prior_matches_projected_rates():
    rows = games_for("young", 2024, 20, date(2024, 1, 1), minutes=30, pts=10) + games_for("young", 2025, 20, date(2025, 1, 1), minutes=30, pts=13)
    rows += games_for("other", 2024, 20, date(2024, 1, 1), minutes=30, pts=8) + games_for("other", 2025, 20, date(2025, 1, 1), minutes=30, pts=8)
    df = frame(rows)
    bios = pd.DataFrame({"player_id": ["young", "other"], "birth_date": [date(2003, 1, 1), date(1995, 1, 1)]})
    on = pj.ProjectionParams(1.0, "league", "season", True)
    off = pj.ProjectionParams(1.0, "league", "season", False)
    proj, prior = pj.project_with_prior(df, bios, OPEN, 2026, on)
    _, prior_off = pj.project_with_prior(df, bios, OPEN, 2026, off)
    p, p_off = (x.set_index(["player_id", "key"]) for x in (prior, prior_off))
    proj = proj.set_index("player_id")
    assert p.loc[("young", "r_pts"), "value"] * proj.loc["young", "minutes"] == pytest.approx(proj.loc["young", "pts"])
    assert p.loc[("young", "r_pts"), "value"] > p_off.loc[("young", "r_pts"), "value"]
