"""每週對戰的類別勝率（C spec §4）：常態近似。只依賴每類週量與 τ²，不讀名單（D 重用）。"""
import numpy as np
import pandas as pd
from scipy.stats import norm

from analysis.categories import CATEGORIES


def team_amounts(x: pd.DataFrame, ids) -> np.ndarray:
    """陣容各類週量 μ；不在 x 的球員視為 0。"""
    return x.reindex(list(ids)).fillna(0.0)[list(CATEGORIES)].to_numpy(dtype=float).sum(axis=0)


def win_probs(mu_a, n_a, mu_b, n_b, tau2) -> np.ndarray:
    """A 在各類勝 B 的機率 Φ((μ_A − μ_B) / √((n_A + n_B)·τ²))。mu (..., C)、n (...)，可 broadcast。"""
    diff = np.asarray(mu_a, dtype=float) - np.asarray(mu_b, dtype=float)
    var = (np.asarray(n_a, dtype=float) + np.asarray(n_b, dtype=float))[..., None] * np.asarray(tau2, dtype=float)
    diff, var = np.broadcast_arrays(diff, var)
    z = np.divide(diff, np.sqrt(var), out=np.zeros(diff.shape), where=var > 0)
    return norm.cdf(z)


def expected_wins(probs) -> np.ndarray:
    """(..., T, C) 勝率 → 每週預期勝類數：各對手 11 類加總後取平均。"""
    return np.asarray(probs).sum(axis=-1).mean(axis=-1)
