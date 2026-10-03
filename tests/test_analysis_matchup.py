import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

from analysis.categories import CATEGORIES
from analysis.matchup import expected_wins, team_amounts, win_probs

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
