import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

from analysis.categories import CATEGORIES
from analysis.matchup import expected_wins, team_amounts, week_scale, week_win_prob, win_probs

C = len(CATEGORIES)


def test_team_amounts_sums_and_treats_missing_as_zero():
    x = pd.DataFrame([[1.0] * C, [2.0] * C], index=["a", "b"], columns=list(CATEGORIES))
    assert team_amounts(x, ["a", "b", "ghost"]).tolist() == [3.0] * C
    assert team_amounts(x, []).tolist() == [0.0] * C


def test_equal_teams_are_coin_flips():
    mu = np.ones(C)
    assert np.allclose(win_probs(mu, 13, mu, 13, np.ones(C)), 0.5)


def test_hand_calculation_and_direction():
    tau2 = np.full(C, 0.5)
    p = win_probs(np.ones(C), 1, np.zeros(C), 1, tau2)
    assert p[0] == pytest.approx(norm.cdf(1.0))
    assert np.allclose(win_probs(np.zeros(C), 1, np.ones(C), 1, tau2), 1 - norm.cdf(1.0))


def test_zero_variance_is_half():
    assert np.allclose(win_probs(np.ones(C), 0, np.ones(C), 0, np.ones(C)), 0.5)


def test_broadcast_over_candidates_and_opponents():
    mu_me = np.zeros((4, 1, C)) + np.arange(4)[:, None, None]
    mu_opp = np.zeros((1, 3, C))
    p = win_probs(mu_me, np.full((4, 1), 13), mu_opp, np.full((1, 3), 13), np.ones(C))
    assert p.shape == (4, 3, C)
    assert np.all(np.diff(p[:, 0, 0]) > 0)


def test_expected_wins_hand_example():
    probs = np.zeros((1, 2, C))
    probs[0, 0, :2] = [0.8, 0.6]
    probs[0, 1, :2] = [0.4, 0.2]
    assert expected_wins(probs).tolist() == pytest.approx([(1.4 + 0.6) / 2])


def test_team_amounts_returns_categories_order_with_shuffled_and_extra_columns():
    cols = list(CATEGORIES)
    x = pd.DataFrame([list(range(C)) + [99.0]], index=["a"], columns=cols + ["extra"])
    shuffled = x[["extra"] + cols[::-1]]
    assert team_amounts(shuffled, ["a"]).tolist() == [float(i) for i in range(C)]


def test_week_win_prob_coin_flips_and_sure_things():
    assert week_win_prob(np.full(C, 0.5)) == pytest.approx(0.5)
    assert week_win_prob(np.ones(C)) == 1.0 and week_win_prob(np.zeros(C)) == 0.0


def test_week_win_prob_hand_examples():
    five = np.array([1.0] * 5 + [0.0] * 5)
    assert week_win_prob(np.append(five, 0.3)) == pytest.approx(0.3)  # 第 6 勝只看最後一類
    assert week_win_prob(np.append(five, 0.5)) == pytest.approx(0.5)  # 已定平手的類別視為勝率 0.5
    two_tossups = np.array([1.0] * 5 + [0.0] * 4 + [0.5, 0.5])
    assert week_win_prob(two_tossups) == pytest.approx(0.75)  # 兩類至少贏一類
    # 6 類各 0.55、5 類各 0.45：與窮舉 2^11 種結果加總一致
    p = np.array([0.55] * 6 + [0.45] * 5)
    exact = sum(np.prod(np.where(np.array(bits), p, 1 - p))
                for bits in np.ndindex(*(2,) * C) if sum(bits) >= 6)
    assert week_win_prob(p) == pytest.approx(exact)


def test_week_win_prob_broadcasts_and_is_monotone():
    probs = np.full((3, 2, C), 0.5)
    probs[1] = 0.6
    probs[2] = 0.7
    w = week_win_prob(probs)
    assert w.shape == (3, 2) and np.all(np.diff(w[:, 0]) > 0)


def test_week_win_prob_is_exact_when_six_categories_are_decided():
    # 浮點誤差不可讓穩贏週的 W 變成 0.9999999999999999（否則「W 相同時比 E」會被誤差左右）
    rng = np.random.default_rng(0)
    rest = rng.uniform(size=(200, 5))
    assert (week_win_prob(np.concatenate([np.ones((200, 6)), rest], axis=1)) == 1.0).all()
    assert (week_win_prob(np.concatenate([np.zeros((200, 6)), rest], axis=1)) == 0.0).all()


def test_week_scale_widens_with_days_left():
    assert week_scale(2.5, 1.0, 1.0) == pytest.approx(5.0)          # 週初：k × (1 + a)
    assert week_scale(2.5, 1.0, 0.5) == pytest.approx(3.125)        # 平方：剩一半天數只加 a / 4
    assert week_scale(2.5, 0.0, 1.0) == 2.5 and week_scale(2.5, 4.0, 0.0) == 2.5
