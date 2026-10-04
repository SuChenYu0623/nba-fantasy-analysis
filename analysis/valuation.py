"""第 2 層：估價（spec §5）。Z／G-score、替補等級、拍賣金額（金額公式依 2026-10-04-replacement-band-design.md §3）。"""
import json
import math
from pathlib import Path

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


def auction_dollars(total_sorted: pd.Series, spots: int = ROSTER_SPOTS, budget: int = BUDGET,
                    delta: float = 0.0) -> np.ndarray:
    """拍賣金額（replacement band spec §3）：v_N 為第 spots 名的總分，替補線 L ＝ v_N ＋ δ。
    總分 > L：$1 ＋ (v − L) ÷ Σ(v − L) × (budget − spots)，Σ 只加總分 > L 的人；v_N − δ ≤ 總分 ≤ L：$1（含第 spots 名以後）；
    其餘 $0。沒有人總分 > L 時，前 spots 名平分 budget − spots（與現行公式前 spots 名全部同分時的處理相同）。"""
    if not math.isfinite(delta) or delta < 0:
        raise ValueError(f"replacement delta must be a non-negative number, got {delta}")
    total = total_sorted.to_numpy(dtype=float)
    floor = total[spots - 1]
    above = np.clip(total - (floor + delta), 0, None)
    dollars = np.where(total >= floor - delta, 1.0, 0.0)
    extra = budget - spots
    if above.sum() > 0:
        dollars += above / above.sum() * extra
    else:
        dollars[:spots] += extra / spots
    return dollars


def check_dollars(values: pd.DataFrame, spots: int = ROSTER_SPOTS, budget: int = BUDGET) -> None:
    """金額完整性（replacement band spec §3）：前 spots 名加總為 budget 且每人 ≥ $1；之後的名次只能是 $0 或 $1。"""
    top = values["rank"] <= spots
    total = values.loc[top, "dollars"].sum()
    if abs(total - budget) > 1e-6:
        raise ValueError(f"top {spots} dollars sum to {total:.4f}, expected {budget}")
    if int(top.sum()) != spots or (values.loc[top, "dollars"] < 1).any():
        raise ValueError(f"every player ranked 1..{spots} must have >= $1")
    if not values.loc[~top, "dollars"].isin([0.0, 1.0]).all():
        raise ValueError(f"players ranked below {spots} must have $0 or $1")


def value_players(proj: pd.DataFrame, weeks: int, method: str, tau2: dict[str, float] | None = None,
                  spots: int = ROSTER_SPOTS, budget: int = BUDGET, replacement_delta: float = 0.0) -> pd.DataFrame:
    """排名與金額；replacement_delta 為同級區間 δ（只影響金額，不影響總分與排名）。"""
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
    out["dollars"] = auction_dollars(out["total"], spots, budget, replacement_delta)
    out["method"] = method
    return out.reset_index()[VALUE_COLUMNS]


def add_per_game(values: pd.DataFrame, proj: pd.DataFrame, weeks: int, method: str,
                 tau2: dict[str, float] | None = None) -> pd.DataFrame:
    """每場價值（teams spec §3.3）：同一份預測、每位球員 games 設為 weeks（每週 1 場），同方法同 τ² 再估一次，
    total、rank 存為 per_game_total、per_game_rank；不算金額。"""
    per_game = value_players(proj.assign(games=float(weeks)), weeks, method, tau2).set_index("player_id")
    return values.assign(per_game_total=values["player_id"].map(per_game["total"]),
                         per_game_rank=values["player_id"].map(per_game["rank"]))


def load_replacement_delta(path: Path) -> float | None:
    """params.json 的 valuation.replacement_delta（replacement band spec §4–§5）；沒有這個鍵時為 None。
    呼叫前須已確認檔案存在且有 valuation 區塊（load_params／load_inseason_params）。"""
    block = json.loads(path.read_text())["valuation"]
    if "replacement_delta" not in block:
        return None
    try:
        delta = float(block["replacement_delta"])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"params.json is invalid: {type(exc).__name__}: {exc}") from exc
    if not math.isfinite(delta) or delta < 0:
        raise ValueError("params.json is invalid: valuation.replacement_delta must be a non-negative number")
    return delta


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
