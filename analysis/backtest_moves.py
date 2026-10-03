"""勝率校準驗證（C spec §6）：隨機組聯盟，以歷史逐週資料比對預測勝率與實際勝負。"""
import json
from datetime import date
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

from analysis import data as wh
from analysis.backtest import BACKTEST_TARGETS, _table
from analysis.categories import CATEGORIES, NEGATIVE, PCT, STAT_COLUMNS
from analysis.projection import TRAIN_SEASONS, ProjectionParams, project
from analysis.valuation import contributions, value_players, weekly_expectation, weekly_variance

LEAGUES = 50
POOL_TOP = 200
TEAMS = 12
ROSTER_SIZE = 13
SEED = 0
BINS = 10
MIN_BIN = 500
MAX_GAP = 0.10
K_GRID = (1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0)
_IDX = {c: i for i, c in enumerate(STAT_COLUMNS)}


def outcomes(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """週總量 (..., S) → A 在各類的實際結果 (..., C)：勝 1、負 0、平 0.5；命中率以總投進 ÷ 總出手（無出手為 0）。"""
    out = []
    for cat in CATEGORIES:
        if cat in PCT:
            mk, att = PCT[cat]
            va = np.divide(a[..., _IDX[mk]], a[..., _IDX[att]], out=np.zeros(a.shape[:-1]), where=a[..., _IDX[att]] > 0)
            vb = np.divide(b[..., _IDX[mk]], b[..., _IDX[att]], out=np.zeros(b.shape[:-1]), where=b[..., _IDX[att]] > 0)
        else:
            va, vb = a[..., _IDX[cat]], b[..., _IDX[cat]]
        if cat in NEGATIVE:
            va, vb = vb, va
        out.append(np.where(va > vb, 1.0, np.where(va < vb, 0.0, 0.5)))
    return np.stack(out, axis=-1)


def simulate_league(weekly: pd.DataFrame, tau2: dict[str, float], ranked: list[str], season_weeks: pd.DataFrame,
                    rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """一個隨機聯盟：TEAMS 隊 × ROSTER_SIZE 人，從 ranked 不重複抽。回傳（z, 實際結果），只計雙方當週都有出賽的週。
    z ＝ (μ_i − μ_j) / √((n_i + n_j)·τ²)（k = 1）；勝率為 Φ(z / √k)。"""
    picks = rng.choice(np.asarray(ranked), TEAMS * ROSTER_SIZE, replace=False)
    rosters = picks.reshape(TEAMS, ROSTER_SIZE)
    x = contributions(weekly, list(picks))[list(CATEGORIES)]
    mu = np.array([x.reindex(r).fillna(0.0).to_numpy(dtype=float).sum(axis=0) for r in rosters])
    team_of = {pid: t for t, r in enumerate(rosters) for pid in r}
    sw = season_weeks[season_weeks["player_id"].isin(team_of)]
    weeks = sorted(sw["week_num"].unique())
    totals = np.zeros((len(weeks), TEAMS, len(STAT_COLUMNS)))
    played = np.zeros((len(weeks), TEAMS), dtype=bool)
    w_index = {w: i for i, w in enumerate(weeks)}
    stats = sw[list(STAT_COLUMNS)].to_numpy(dtype=float)
    for (w, pid, gp), row in zip(sw[["week_num", "player_id", "games_played"]].itertuples(index=False), stats):
        totals[w_index[w], team_of[pid]] += row
        played[w_index[w], team_of[pid]] |= gp > 0
    tau = np.array([tau2[c] for c in CATEGORIES], dtype=float)
    pairs = np.array(list(combinations(range(TEAMS), 2)))
    diff = mu[pairs[:, 0]] - mu[pairs[:, 1]]
    sd = np.sqrt(2 * ROSTER_SIZE * tau)[None, :]
    z = np.divide(diff, sd, out=np.zeros(diff.shape), where=sd > 0)
    actual = outcomes(totals[:, pairs[:, 0]], totals[:, pairs[:, 1]])
    valid = played[:, pairs[:, 0]] & played[:, pairs[:, 1]]
    z_all = np.broadcast_to(z, actual.shape)
    return z_all[valid].ravel(), actual[valid].ravel()


def calibration(pred: np.ndarray, actual: np.ndarray) -> tuple[pd.DataFrame, float, float, bool]:
    """10 分位校準表、Brier、一律 0.5 的基準 Brier、是否通過（spec §6 的明顯偏差判定）。"""
    pred, actual = np.asarray(pred, dtype=float), np.asarray(actual, dtype=float)
    bins = pd.qcut(pred, BINS, labels=False, duplicates="drop")
    table = pd.DataFrame({"bin": bins, "pred": pred, "actual": actual}).groupby("bin").agg(
        n=("pred", "size"), pred_mean=("pred", "mean"), actual_mean=("actual", "mean")).reset_index()
    table["gap"] = (table["pred_mean"] - table["actual_mean"]).abs()
    brier = float(np.mean((pred - actual) ** 2))
    base = float(np.mean((0.5 - actual) ** 2))
    flagged = ((table["n"] >= MIN_BIN) & (table["gap"] > MAX_GAP)).any()
    return table, brier, base, bool(brier < base and not flagged)


def _probs(z: np.ndarray, k: float) -> np.ndarray:
    return norm.cdf(z / np.sqrt(k))


def _brier(z: np.ndarray, actual: np.ndarray, k: float) -> float:
    return float(np.mean((_probs(z, k) - actual) ** 2))


def _best_k(z: np.ndarray, actual: np.ndarray) -> float:
    """K_GRID 中池化 Brier 最小者；同分取較小的 k。"""
    return min(K_GRID, key=lambda k: (_brier(z, actual, k), k))


def run_backtest_moves(conn, report_dir: Path, params_path: Path, run_date: date, targets=BACKTEST_TARGETS,
                       leagues: int | None = None) -> tuple[dict, bool, Path]:
    leagues = LEAGUES if leagues is None else leagues
    raw = json.loads(params_path.read_text())
    params = ProjectionParams(**raw["projection"])
    games, bios, openers = wh.load_games(conn), wh.load_bios(conn), wh.load_openers(conn)
    week_counts, player_weeks = wh.load_week_counts(conn), wh.load_player_weeks(conn)
    zs, actuals = {}, {}
    for t in targets:
        proj = project(games, bios, openers[t], t, params)
        window = player_weeks[(player_weeks["season"] >= t - TRAIN_SEASONS) & (player_weeks["season"] < t)]
        tau2 = weekly_variance(window)
        ranked = value_players(proj, week_counts[t], "g", tau2)["player_id"].head(POOL_TOP).tolist()
        weekly = weekly_expectation(proj, week_counts[t])
        season_weeks = player_weeks[player_weeks["season"] == t]
        rng = np.random.default_rng(SEED + t)
        sims = [simulate_league(weekly, tau2, ranked, season_weeks, rng) for _ in range(leagues)]
        zs[t] = np.concatenate([z for z, _ in sims])
        actuals[t] = np.concatenate([a for _, a in sims])
    z_all, a_all = np.concatenate(list(zs.values())), np.concatenate(list(actuals.values()))
    k_star = _best_k(z_all, a_all)
    table, brier, base, pooled_ok = calibration(_probs(z_all, k_star), a_all)
    table1, brier1, _, ok1 = calibration(_probs(z_all, 1.0), a_all)
    per_season, cross, cross_ok = [], [], True
    for t in targets:
        _, b, bs, _ = calibration(_probs(zs[t], k_star), actuals[t])
        per_season.append({"季": t, "樣本數": len(zs[t]), "Brier": b, "基準 Brier": bs})
        others = [s for s in targets if s != t]
        if not others:
            continue
        k_other = _best_k(np.concatenate([zs[s] for s in others]), np.concatenate([actuals[s] for s in others]))
        ct, cb, cbase, cpass = calibration(_probs(zs[t], k_other), actuals[t])
        cross.append({"季": t, "由其他季選出的 k": k_other, "Brier": cb, "基準 Brier": cbase,
                      "最大分位差距": float(ct["gap"].max()), "通過": cpass})
        cross_ok &= cpass
    passed = bool(pooled_ok and cross_ok)
    report_path = report_dir / f"{run_date.isoformat()}-moves-calibration.md"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n\n".join([
        "# 勝率校準報告",
        "依 spec `docs/superpowers/specs/2026-10-03-waiver-trade-design.md` §6 產生。",
        f"- 季別：{list(targets)}；每季 {leagues} 個隨機聯盟（{TEAMS} 隊 × {ROSTER_SIZE} 人，預測金額前 {POOL_TOP} 名）",
        "- 勝率 ＝ Φ(z / √k)，等同 σ² ＝ k × |R| × τ²；k 由下表池化 Brier 最小者選出。",
        "## 各 k 的池化 Brier（基準為一律預測 0.5）",
        _table(pd.DataFrame({"k": K_GRID, "Brier": [_brier(z_all, a_all, k) for k in K_GRID]})),
        f"選定 k* ＝ {k_star}；基準 Brier ＝ {base:.4f}。",
        f"## 各季 Brier（k* ＝ {k_star}）",
        _table(pd.DataFrame(per_season + [{"季": "全部", "樣本數": len(z_all), "Brier": brier, "基準 Brier": base}])),
        "## 跨季檢查（每季用其他季選 k，再評估該季）",
        _table(pd.DataFrame(cross)) if cross else "（只有一季，無跨季檢查）",
        f"## 10 分位校準（k* ＝ {k_star}；預測平均 vs 實際勝率）",
        _table(table),
        f"## 對照：k ＝ 1 的 10 分位校準（Brier {brier1:.4f}；{'通過' if ok1 else '明顯偏差'}）",
        _table(table1),
        f"## 判定：{'通過' if passed else '明顯偏差'}",
        f"池化資料在 k* 下、且每季在跨季選出的 k 下，皆須無任一分位（樣本 ≥ {MIN_BIN}）差距超過 {MAX_GAP}，且 Brier 優於基準。",
    ]) + "\n")
    if passed:
        block = {"variance_scale": k_star, "report": str(report_path.relative_to(params_path.parent.parent))}
        params_path.write_text(json.dumps(raw | {"moves": block}, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    summary = {"variance_scale": k_star, "brier": brier, "baseline": base, "max_gap": float(table["gap"].max()),
               "passed": passed}
    return summary, passed, report_path
