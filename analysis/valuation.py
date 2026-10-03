"""第 2 層：估價（spec §5）。Z／G-score、替補等級、拍賣金額。"""
import numpy as np
import pandas as pd

from analysis.categories import CATEGORIES, NEGATIVE, PCT

ROSTER_SPOTS = 156
BUDGET = 2400
MIN_WEEKS = 15
MAX_POOL_ITERATIONS = 50
COUNT_SOURCE = {"tpm": "tpm", "pts": "pts", "reb": "reb", "ast": "ast", "stl": "stl", "blk": "blk", "tov": "tov", "dd": "dd_rate"}
WEEKLY_STATS = ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov", "dd_rate")
VALUE_COLUMNS = ["player_id", *CATEGORIES, "total", "rank", "dollars", "method"]


def weekly_expectation(proj: pd.DataFrame, weeks: int) -> pd.DataFrame:
    p = proj.set_index("player_id")
    return p[list(WEEKLY_STATS)].mul(p["games"] / weeks, axis=0)


def contributions(wk: pd.DataFrame, pool) -> pd.DataFrame:
    x = pd.DataFrame(index=wk.index)
    for cat in CATEGORIES:
        if cat in PCT:
            mk, att = PCT[cat]
            attempts = wk.loc[pool, att].sum()
            pool_pct = wk.loc[pool, mk].sum() / attempts if attempts > 0 else 0.0
            x[cat] = wk[mk] - wk[att] * pool_pct
        else:
            x[cat] = -wk[COUNT_SOURCE[cat]] if cat in NEGATIVE else wk[COUNT_SOURCE[cat]]
    return x


def category_scores(x: pd.DataFrame, pool, tau2: dict[str, float] | None = None) -> pd.DataFrame:
    scores = pd.DataFrame(index=x.index)
    for cat in CATEGORIES:
        mu = x.loc[pool, cat].mean()
        var = x.loc[pool, cat].var(ddof=0) + (tau2[cat] if tau2 is not None else 0.0)
        scores[cat] = (x[cat] - mu) / np.sqrt(var) if var > 0 else 0.0
    return scores


def _ranked(total: pd.Series) -> pd.Index:
    order = pd.DataFrame({"total": total.to_numpy(), "player_id": total.index}).sort_values(
        ["total", "player_id"], ascending=[False, True], kind="mergesort")
    return pd.Index(order["player_id"], name="player_id")


def auction_dollars(total_sorted: pd.Series, spots: int = ROSTER_SPOTS, budget: int = BUDGET) -> np.ndarray:
    total = total_sorted.to_numpy(dtype=float)
    var = np.clip(total[:spots] - total[spots - 1], 0, None)
    dollars = np.zeros(len(total))
    extra = budget - spots
    dollars[:spots] = 1 + (var / var.sum() * extra if var.sum() > 0 else extra / spots)
    return dollars


def check_dollars(values: pd.DataFrame, spots: int = ROSTER_SPOTS, budget: int = BUDGET) -> None:
    total = values["dollars"].sum()
    if abs(total - budget) > 1e-6:
        raise ValueError(f"dollars sum to {total:.4f}, expected {budget}")
    paid = int((values["dollars"] >= 1).sum())
    if paid != spots:
        raise ValueError(f"{paid} players have >= $1, expected {spots}")


def value_players(proj: pd.DataFrame, weeks: int, method: str, tau2: dict[str, float] | None = None,
                  spots: int = ROSTER_SPOTS, budget: int = BUDGET) -> pd.DataFrame:
    if method not in ("z", "g"):
        raise ValueError(f"unknown method {method}")
    if method == "g" and tau2 is None:
        raise ValueError("method 'g' requires tau2")
    wk = weekly_expectation(proj, weeks)
    if len(wk) < spots:
        raise ValueError(f"need at least {spots} players, got {len(wk)}")
    pool = wk.index
    for _ in range(MAX_POOL_ITERATIONS):
        scores = category_scores(contributions(wk, pool), pool, tau2 if method == "g" else None)
        total = scores.sum(axis=1)
        new_pool = _ranked(total)[:spots]
        if set(new_pool) == set(pool):
            break
        pool = new_pool
    else:
        raise ValueError(f"valuation pool did not converge after {MAX_POOL_ITERATIONS} iterations")
    order = _ranked(total)
    out = scores.loc[order].copy()
    out["total"] = total.loc[order]
    out["rank"] = np.arange(1, len(out) + 1)
    out["dollars"] = auction_dollars(out["total"], spots, budget)
    out["method"] = method
    return out.reset_index()[VALUE_COLUMNS]


def add_per_game(values: pd.DataFrame, proj: pd.DataFrame, weeks: int, method: str,
                 tau2: dict[str, float] | None = None) -> pd.DataFrame:
    """每場價值（teams spec §3.3）：同一份預測、每位球員 games 設為 weeks（每週 1 場），同方法同 τ² 再估一次，
    total、rank 存為 per_game_total、per_game_rank；不算金額。"""
    per_game = value_players(proj.assign(games=float(weeks)), weeks, method, tau2).set_index("player_id")
    return values.assign(per_game_total=values["player_id"].map(per_game["total"]),
                         per_game_rank=values["player_id"].map(per_game["rank"]))


def weekly_variance(player_weeks: pd.DataFrame, min_weeks: int = MIN_WEEKS) -> dict[str, float]:
    """每週隨機起伏 τ²：以「同一季出賽 ≥ min_weeks 週」的球員季為代理球員池，取週間變異的平均。"""
    w = player_weeks.copy()
    sizes = w.groupby(["season", "player_id"])["week_num"].transform("size")
    w = w[sizes >= min_weeks]
    keys = [w["season"], w["player_id"]]
    tau2 = {}
    for cat in CATEGORIES:
        if cat in PCT:
            mk, att = PCT[cat]
            attempts = w.groupby(keys)[att].transform("sum")
            pct = (w.groupby(keys)[mk].transform("sum") / attempts).where(attempts > 0, 0.0)
            vals = w[mk] - w[att] * pct
        else:
            vals = w[cat]
        tau2[cat] = float(vals.groupby(keys).var(ddof=1).mean())
    return tau2
