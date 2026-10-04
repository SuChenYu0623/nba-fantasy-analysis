"""兩層回測（spec §4.6、§5.5）、報告與 params.json。"""
import json
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import t as student_t

from analysis import data as wh
from analysis.categories import CATEGORIES, PCT
from analysis.projection import (
    GAMES_KS, TRAIN_SEASONS, ProjectionParams, project, projection_grid, shrinkage_strengths,
    time_weights, training_window,
)
from analysis.simulate import TEAMS, eligible_slots, run_league, season_data
from analysis.valuation import value_players, weekly_variance

BACKTEST_TARGETS = (2025, 2026)
EVAL_MINUTES = 500
SEEDS = 20
COUNT_PRED = {"tpm": "tpm", "pts": "pts", "reb": "reb", "ast": "ast", "stl": "stl", "blk": "blk", "tov": "tov", "dd": "dd_rate"}


def standardized_rmse(pred, actual, weights) -> float:
    pred, actual, w = (np.asarray(x, dtype=float) for x in (pred, actual, weights))
    w = w / w.sum()
    rmse = np.sqrt((w * (pred - actual) ** 2).sum())
    mean = (w * actual).sum()
    sd = np.sqrt((w * (actual - mean) ** 2).sum())
    return float(rmse / sd) if sd > 0 else float(rmse)


def per_game_errors(proj: pd.DataFrame, games: pd.DataFrame, target_season: int,
                    min_minutes: float = EVAL_MINUTES) -> dict[str, float]:
    actual = games[games["season"] == target_season]
    tot = actual.groupby("player_id").sum(numeric_only=True)
    gp = actual.groupby("player_id").size()
    p = proj.set_index("player_id")
    ids = tot.index[(tot["minutes"] >= min_minutes) & tot.index.isin(p.index)]
    tot, gp, p = tot.loc[ids], gp.loc[ids], p.loc[ids]
    errors = {}
    for cat in CATEGORIES:
        if cat in PCT:
            mk, att = PCT[cat]
            mask = (tot[att] > 0) & (p[att] > 0)
            a, pr = tot.loc[mask, mk] / tot.loc[mask, att], p.loc[mask, mk] / p.loc[mask, att]
        else:
            mask = pd.Series(True, index=ids)
            a, pr = tot[cat] / gp, p[COUNT_PRED[cat]]
        errors[cat] = standardized_rmse(pr, a, tot.loc[mask, "minutes"])
    errors["mean"] = float(np.mean([errors[c] for c in CATEGORIES]))
    return errors


def games_error(proj: pd.DataFrame, games: pd.DataFrame, target_season: int) -> float:
    prev = games[games["season"] == target_season - 1].groupby("player_id")["minutes"].sum()
    actual = games[games["season"] == target_season].groupby("player_id").size()
    p = proj.set_index("player_id")["games"]
    ids = prev.index[prev >= EVAL_MINUTES].intersection(p.index)
    played = actual.reindex(ids, fill_value=0)
    return float(np.sqrt(((p.loc[ids] - played) ** 2).mean()))


def run_layer1(games, bios, openers, targets=BACKTEST_TARGETS):
    rows = []
    for params in projection_grid():
        errs = [per_game_errors(project(games, bios, openers[t], t, params), games, t) for t in targets]
        row = {k: v for k, v in asdict(params).items() if k != "games_k"}
        row |= {cat: float(np.mean([e[cat] for e in errs])) for cat in CATEGORIES}
        row["score"] = float(np.mean([e["mean"] for e in errs]))
        rows.append(row)
    grid = pd.DataFrame(rows).sort_values(
        ["score", "decay", "shrink_target", "minutes_basis", "age_adjust"], kind="mergesort"
    ).reset_index(drop=True)
    top = grid.iloc[0]
    best = ProjectionParams(float(top["decay"]), str(top["shrink_target"]), str(top["minutes_basis"]), bool(top["age_adjust"]))
    games_rows = []
    for k in GAMES_KS:
        candidate = replace(best, games_k=k)
        rmse = np.mean([games_error(project(games, bios, openers[t], t, candidate), games, t) for t in targets])
        games_rows.append({"games_k": k, "rmse": float(rmse)})
    games_results = pd.DataFrame(games_rows)
    best_k = float(games_results.sort_values(["rmse", "games_k"], kind="mergesort").iloc[0]["games_k"])
    return grid, games_results, replace(best, games_k=best_k)


def summarize(values) -> dict:
    arr = np.asarray(values, dtype=float)
    half = student_t.ppf(0.975, len(arr) - 1) * arr.std(ddof=1) / np.sqrt(len(arr)) if len(arr) > 1 else 0.0
    return {"mean": float(arr.mean()), "ci_low": float(arr.mean() - half), "ci_high": float(arr.mean() + half), "n": int(len(arr))}


def compare_methods(proj: pd.DataFrame, weeks: int, tau2: dict, data, seeds: int = SEEDS) -> dict:
    rankings = {m: value_players(proj, weeks, m, tau2 if m == "g" else None)["player_id"].tolist() for m in ("z", "g")}
    eligibility = {pid: eligible_slots(pos) for pid, pos in zip(proj["player_id"], proj["position"])}
    out = {}
    for tested, baseline in (("g", "z"), ("z", "g")):
        seat_means, blocked = [], []
        for seat in range(TEAMS):
            rates = []
            for seed in range(seeds):
                rate, b = run_league(rankings[tested], rankings[baseline], seat, seed, data, eligibility)
                rates.append(rate)
                blocked.append(b)
            seat_means.append(float(np.mean(rates)))
        out[f"{tested}_vs_{baseline}"] = summarize(seat_means) | {"blocked_per_team_week": float(np.mean(blocked))}
    return out


def choose_method(layer2: dict[int, dict]) -> str:
    g = np.mean([r["g_vs_z"]["mean"] for r in layer2.values()])
    z = np.mean([r["z_vs_g"]["mean"] for r in layer2.values()])
    return "g" if g >= z else "z"


def _table(df: pd.DataFrame, floatfmt: str = "{:.4f}") -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in df.itertuples(index=False):
        lines.append("| " + " | ".join(floatfmt.format(v) if isinstance(v, float) else str(v) for v in row) + " |")
    return "\n".join(lines)


def render_report(*, grid, games_results, strengths, layer2, params, coverage) -> str:
    param_cols = ["decay", "shrink_target", "minutes_basis", "age_adjust"]
    effects = []
    for col in param_cols:
        means = grid.groupby(col)["score"].mean()
        effects.append(f"- `{col}`：" + "、".join(f"{k} = {v:.4f}" for k, v in means.items()))
    l2_rows = []
    for season, res in sorted(layer2.items()):
        for key, s in res.items():
            l2_rows.append({"季": season, "比較": key, "平均勝率": s["mean"], "95% CI 下限": s["ci_low"],
                            "95% CI 上限": s["ci_high"], "樣本數": s["n"], "每隊每週因位置限制坐板凳": s["blocked_per_team_week"]})
    k_rows = [{"季": s, **{k: v for k, v in ks.items()}} for s, ks in sorted(strengths.items())]
    return "\n\n".join([
        "# 回測報告",
        "依 spec `docs/superpowers/specs/2026-10-03-preseason-valuation-design.md` §4.6、§5.5 產生。",
        "## 第 1 層：預測（標準化 RMSE，越低越好）",
        "### 前 20 名候選組合",
        _table(grid.head(20)),
        "### 單一參數的平均影響（其他參數取全部組合平均）",
        "\n".join(effects),
        "### 出賽場數收縮強度 `k_g`（RMSE，場）",
        _table(games_results),
        "### 各類收縮強度 `k_c`（勝出參數、訓練窗口）",
        _table(pd.DataFrame(k_rows), "{:.1f}"),
        "## 第 2 層：估價（模擬聯盟，受測隊整季勝率，12 隊平均 = 0.5）",
        _table(pd.DataFrame(l2_rows)),
        "## 參數（寫入 projections/params.json）",
        "```json\n" + json.dumps(params, indent=2, ensure_ascii=False, sort_keys=True) + "\n```",
        "## 附錄",
        f"- 資料季別：{coverage['seasons']}；回測目標季：{list(layer2) or list(BACKTEST_TARGETS)}",
        f"- 訓練窗口：目標季前 {TRAIN_SEASONS} 季，只用開幕日前的資料",
        f"- 模擬：每季 12 個順位 × {coverage['seeds']} 組配對種子（seed 0..{coverage['seeds'] - 1}）",
        "- 信賴區間以 12 個順位為獨立樣本（每個順位內的配對種子取平均）",
    ]) + "\n"


def kept_valuation(params_path: Path) -> dict:
    """舊 params.json 的 valuation.replacement_delta（replacement band spec §5：backtest 重寫時保留）；
    檔案不存在、無法解析或沒有這個鍵時為空 dict。"""
    try:
        return {"replacement_delta": json.loads(params_path.read_text())["valuation"]["replacement_delta"]}
    except (FileNotFoundError, json.JSONDecodeError, KeyError, TypeError):
        return {}


def run_backtest(conn, report_dir: Path, params_path: Path, run_date: date, seeds: int = SEEDS,
                 targets=BACKTEST_TARGETS) -> dict:
    report_path = report_dir / f"{run_date.isoformat()}-backtest.md"
    report_rel = str(report_path.relative_to(params_path.parent.parent))
    games, bios = wh.load_games(conn), wh.load_bios(conn)
    openers, week_counts = wh.load_openers(conn), wh.load_week_counts(conn)
    player_weeks = wh.load_player_weeks(conn)
    for name, source in (("openers", openers), ("week_counts", week_counts)):
        missing = [t for t in targets if t not in source]
        if missing:
            raise ValueError(f"回測目標季 {missing} 不在 {name} 中")
    grid, games_results, best = run_layer1(games, bios, openers, targets)
    layer2, strengths = {}, {}
    for t in targets:
        train = training_window(games, t, openers[t])
        strengths[t] = shrinkage_strengths(train, time_weights(train["game_date"], openers[t], best.decay), best.shrink_target, best.minutes_basis)
        proj = project(games, bios, openers[t], t, best)
        window = player_weeks[(player_weeks["season"] >= t - TRAIN_SEASONS) & (player_weeks["season"] < t)]
        layer2[t] = compare_methods(proj, week_counts[t], weekly_variance(window), season_data(games[games["season"] == t]), seeds)
    params = {
        "generated": run_date.isoformat(),
        "projection": asdict(best),
        "report": report_rel,
        "valuation": {"method": choose_method(layer2)} | kept_valuation(params_path),
    }
    report_dir.mkdir(parents=True, exist_ok=True)
    coverage = {"seasons": sorted(games["season"].unique().tolist()), "seeds": seeds}
    report_path.write_text(render_report(grid=grid, games_results=games_results, strengths=strengths,
                                         layer2=layer2, params=params, coverage=coverage))
    params_path.parent.mkdir(parents=True, exist_ok=True)
    params_path.write_text(json.dumps(params, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    return params
