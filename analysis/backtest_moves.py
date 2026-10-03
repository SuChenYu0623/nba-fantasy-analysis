"""勝率校準驗證（C spec §6）：隨機組聯盟，以歷史逐週資料比對預測勝率與實際勝負。"""
import json
from datetime import date
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd

from analysis import data as wh
from analysis.backtest import BACKTEST_TARGETS, _table
from analysis.categories import CATEGORIES, NEGATIVE, PCT, STAT_COLUMNS
from analysis.matchup import win_probs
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
    """一個隨機聯盟：TEAMS 隊 × ROSTER_SIZE 人，從 ranked 不重複抽。回傳（預測勝率, 實際結果），只計雙方當週都有出賽的週。"""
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
    pred = win_probs(mu[pairs[:, 0]], ROSTER_SIZE, mu[pairs[:, 1]], ROSTER_SIZE, tau)
    actual = outcomes(totals[:, pairs[:, 0]], totals[:, pairs[:, 1]])
    valid = played[:, pairs[:, 0]] & played[:, pairs[:, 1]]
    pred_all = np.broadcast_to(pred, actual.shape)
    return pred_all[valid].ravel(), actual[valid].ravel()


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


def run_backtest_moves(conn, report_dir: Path, params_path: Path, run_date: date, targets=BACKTEST_TARGETS,
                       leagues: int | None = None) -> tuple[dict, bool, Path]:
    leagues = LEAGUES if leagues is None else leagues
    raw = json.loads(params_path.read_text())
    params = ProjectionParams(**raw["projection"])
    games, bios, openers = wh.load_games(conn), wh.load_bios(conn), wh.load_openers(conn)
    week_counts, player_weeks = wh.load_week_counts(conn), wh.load_player_weeks(conn)
    preds, actuals, per_season = [], [], []
    for t in targets:
        proj = project(games, bios, openers[t], t, params)
        window = player_weeks[(player_weeks["season"] >= t - TRAIN_SEASONS) & (player_weeks["season"] < t)]
        tau2 = weekly_variance(window)
        ranked = value_players(proj, week_counts[t], "g", tau2)["player_id"].head(POOL_TOP).tolist()
        weekly = weekly_expectation(proj, week_counts[t])
        season_weeks = player_weeks[player_weeks["season"] == t]
        rng = np.random.default_rng(SEED + t)
        sp, sa = [], []
        for _ in range(leagues):
            p, a = simulate_league(weekly, tau2, ranked, season_weeks, rng)
            sp.append(p)
            sa.append(a)
        sp, sa = np.concatenate(sp), np.concatenate(sa)
        _, b, base, _ = calibration(sp, sa)
        per_season.append({"季": t, "樣本數": len(sp), "Brier": b, "基準 Brier": base})
        preds.append(sp)
        actuals.append(sa)
    table, brier, base, passed = calibration(np.concatenate(preds), np.concatenate(actuals))
    report_path = report_dir / f"{run_date.isoformat()}-moves-calibration.md"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n\n".join([
        "# 勝率校準報告",
        "依 spec `docs/superpowers/specs/2026-10-03-waiver-trade-design.md` §6 產生。",
        f"- 季別：{list(targets)}；每季 {leagues} 個隨機聯盟（{TEAMS} 隊 × {ROSTER_SIZE} 人，預測金額前 {POOL_TOP} 名）",
        "## Brier（越低越好；基準為一律預測 0.5）",
        _table(pd.DataFrame(per_season + [{"季": "全部", "樣本數": len(np.concatenate(preds)), "Brier": brier, "基準 Brier": base}])),
        "## 10 分位校準（預測平均 vs 實際勝率）",
        _table(table),
        f"## 判定：{'通過' if passed else '明顯偏差'}",
        f"任一分位（樣本 ≥ {MIN_BIN}）差距超過 {MAX_GAP}，或 Brier 不優於基準，即為明顯偏差。",
    ]) + "\n")
    return {"brier": brier, "baseline": base, "max_gap": float(table["gap"].max()), "passed": passed}, passed, report_path
