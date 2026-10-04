"""每週對戰的類別勝率（C spec §4）：常態近似；以及由各類勝率算出的本週勝率（amendment spec §3.1）。
只依賴每類週量與 τ²，不讀名單（D 重用）。"""
import numpy as np
import pandas as pd
from scipy.stats import norm

from analysis.categories import CATEGORIES

# 本週勝率四捨五入到 1e-12：同一週的不同陣容在穩贏（或必輸）時 W 應完全相同，逐類卷積的浮點誤差（約 1e-16）
# 不可影響「W 相同時比 E」與「只列 ΔW ≥ STREAM_MIN_DELTA」。
WEEK_DECIMALS = 12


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


def week_win_prob(probs) -> np.ndarray:
    """(..., C) 各類勝率 → 贏下本週的機率 W ＝ P(贏的類別數 ≥ C // 2 + 1)，11 類即 ≥ 6（amendment spec §3.1）：
    各類視為獨立的 Bernoulli（勝率 0.5 的已定平手類別也一樣），以 Poisson-binomial 分布逐類卷積精確計算。"""
    p = np.asarray(probs, dtype=float)
    dist = np.zeros(p.shape[:-1] + (p.shape[-1] + 1,))  # dist[..., k] ＝ P(目前為止贏 k 類)
    dist[..., 0] = 1.0
    for i in range(p.shape[-1]):
        q = p[..., i, None]
        shifted = np.concatenate([np.zeros_like(dist[..., :1]), dist[..., :-1]], axis=-1)
        dist = dist * (1 - q) + shifted * q
    return np.round(dist[..., p.shape[-1] // 2 + 1:].sum(axis=-1), WEEK_DECIMALS)


def week_scale(k: float, spread: float, f: float) -> float:
    """本週勝率用的波動倍數 k_W ＝ k × (1 + a × f²)（amendment spec §3.1a）：k 為類別層級的 k*，a 為放寬係數
    （params.json matchup.week_spread），f 為本週尚未發生的天數 ÷ 本週天數。"""
    return k * (1 + spread * f ** 2)
