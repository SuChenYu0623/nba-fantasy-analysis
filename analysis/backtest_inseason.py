"""季中更新回測（spec docs/superpowers/specs/2026-10-03-inseason-update-design.md §6）。"""
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from analysis import data as wh
from analysis.backtest import BACKTEST_TARGETS, _table, per_game_errors
from analysis.inseason import InseasonParams, update_projection
from analysis.projection import ProjectionParams, primary_positions, project_with_prior

LAMBDAS = (0.1, 0.25, 0.5, 1.0)
MINUTES_M0S = (0.5, 1.0, 2.0, 5.0, 10.0)
HALF_LIVES = (2.0, 3.0, 5.0, 10.0, 20.0)
GAMES_G0S = (10.0, 20.0, 41.0)
ROS_MIN_MINUTES = 200
FIRST_WEEK = 2
LAST_WEEKS_EXCLUDED = 3
PRIOR_ONLY = 1e9
FILLER = InseasonParams(0.5, 5.0, 10.0, 20.0)
METRICS = ("rates", "minutes", "games")


@dataclass(frozen=True)
class Fold:
    season: int
    as_of: date
    prior: pd.DataFrame
    season_games: pd.DataFrame
    positions: pd.Series
    schedule: pd.DataFrame
    fallback: pd.Series
    ros: pd.DataFrame


def checkpoints(weeks: pd.DataFrame, season: int) -> list[date]:
    w = weeks[weeks["season"] == season].sort_values("week_num")
    return list(w["start_date"].iloc[FIRST_WEEK - 1 : len(w) - LAST_WEEKS_EXCLUDED])


def build_folds(games, bios, openers, weeks, schedule, params: ProjectionParams, targets) -> list[Fold]:
    folds = []
    dates = pd.to_datetime(games["game_date"])
    for t in targets:
        _, prior = project_with_prior(games, bios, openers[t], t, params)
        prev = games[games["season"] == t - 1].sort_values(["game_date", "event_id"])
        fallback = prev.groupby("player_id")["team_id"].last()
        season_schedule = schedule[schedule["season"] == t]
        for as_of in checkpoints(weeks, t):
            history = games[dates < pd.Timestamp(as_of)]
            folds.append(Fold(t, as_of, prior, history[history["season"] == t], primary_positions(history),
                              season_schedule, fallback, games[(games["season"] == t) & (dates >= pd.Timestamp(as_of))]))
    return folds


def _ros_played(ros: pd.DataFrame) -> pd.DataFrame:
    played = ros[ros["minutes"] > 0]
    stats = played.groupby("player_id")["minutes"].agg(["sum", "size", "mean"])
    return stats[stats["sum"] >= ROS_MIN_MINUTES]


def minutes_error(proj: pd.DataFrame, ros: pd.DataFrame) -> float:
    """預測每場上場時間 vs as_of 之後實際平均，以剩餘出賽場數加權的 RMSE。"""
    stats = _ros_played(ros)
    pred = proj.set_index("player_id")["minutes"].reindex(stats.index)
    ok = pred.notna()
    w = stats.loc[ok, "size"]
    return float(np.sqrt((w * (pred[ok] - stats.loc[ok, "mean"]) ** 2).sum() / w.sum()))


def remaining_games_error(proj: pd.DataFrame, ros: pd.DataFrame) -> float:
    stats = _ros_played(ros)
    pred = proj.set_index("player_id")["games"].reindex(stats.index)
    ok = pred.notna()
    return float(np.sqrt(((pred[ok] - stats.loc[ok, "size"]) ** 2).mean()))


def evaluate(folds: list[Fold], params: InseasonParams) -> pd.DataFrame:
    rows = []
    for f in folds:
        proj = update_projection(f.prior, f.season_games, f.positions, f.schedule, f.fallback, f.as_of, params)
        rows.append({"season": f.season, "as_of": f.as_of,
                     "rates": per_game_errors(proj, f.ros, f.season, ROS_MIN_MINUTES)["mean"],
                     "minutes": minutes_error(proj, f.ros), "games": remaining_games_error(proj, f.ros)})
    return pd.DataFrame(rows, columns=["season", "as_of", *METRICS])


def _search(folds, candidates: list[tuple[dict, InseasonParams]], metric: str) -> tuple[pd.DataFrame, InseasonParams]:
    rows, best, best_score = [], None, np.inf
    for label, params in candidates:
        score = float(evaluate(folds, params)[metric].mean())
        rows.append(label | {metric: score})
        if score < best_score:
            best, best_score = params, score
    return pd.DataFrame(rows), best


def render_report(*, stages: dict[str, pd.DataFrame], summary: pd.DataFrame, detail: pd.DataFrame,
                  verdict: dict[str, bool], block: dict, targets) -> str:
    return "\n\n".join([
        "# 季中更新回測報告",
        "依 spec `docs/superpowers/specs/2026-10-03-inseason-update-design.md` §6 產生。",
        f"- 回測季別：{list(targets)}；時間點：每季第 {FIRST_WEEK} 週到倒數第 {LAST_WEEKS_EXCLUDED + 1} 週的週一",
        f"- 評估對象：時間點之後實際出賽 ≥ {ROS_MIN_MINUTES} 分鐘的球員",
        "## 上場時間（M₀ × 半衰期 h；加權 RMSE，分鐘）",
        _table(stages["minutes"]),
        "## 效率（λ；標準化 RMSE 11 類平均，固定上述最佳上場時間參數）",
        _table(stages["rates"]),
        "## 剩餘場數（G₀；RMSE，場）",
        _table(stages["games"]),
        "## 與基準比較（所有時間點平均，越低越好）",
        _table(summary),
        "## 是否同時優於兩個基準",
        "\n".join(f"- {m}：{'是' if ok else '否'}" for m, ok in verdict.items()),
        "## 各時間點",
        _table(detail),
        "## 參數（通過時寫入 projections/params.json 的 inseason 區塊）",
        "```json\n" + json.dumps(block, indent=2, ensure_ascii=False, sort_keys=True) + "\n```",
    ]) + "\n"


def run_backtest_inseason(conn, report_dir: Path, params_path: Path, run_date: date,
                          targets=BACKTEST_TARGETS) -> tuple[dict, bool, Path]:
    raw = json.loads(params_path.read_text())
    games, bios, openers = wh.load_games(conn), wh.load_bios(conn), wh.load_openers(conn)
    missing = [t for t in targets if t not in openers]
    if missing:
        raise ValueError(f"回測目標季 {missing} 不在 openers 中")
    folds = build_folds(games, bios, openers, wh.load_fantasy_weeks(conn), wh.load_schedule(conn),
                        ProjectionParams(**raw["projection"]), targets)

    minutes_grid, best_m = _search(folds, [
        ({"minutes_m0": m0, "minutes_half_life": h}, InseasonParams(FILLER.lam, m0, h, FILLER.games_g0))
        for m0 in MINUTES_M0S for h in HALF_LIVES], "minutes")
    rates_grid, best_r = _search(folds, [
        ({"lambda": lam}, InseasonParams(lam, best_m.minutes_m0, best_m.minutes_half_life, FILLER.games_g0))
        for lam in LAMBDAS], "rates")
    games_grid, best_g = _search(folds, [
        ({"games_g0": g0}, InseasonParams(FILLER.lam, FILLER.minutes_m0, FILLER.minutes_half_life, g0))
        for g0 in GAMES_G0S], "games")
    chosen = InseasonParams(best_r.lam, best_m.minutes_m0, best_m.minutes_half_life, best_g.games_g0)

    runs = {
        "B（選定）": evaluate(folds, chosen),
        "只用季前": evaluate(folds, InseasonParams(PRIOR_ONLY, PRIOR_ONLY, chosen.minutes_half_life, PRIOR_ONLY)),
        "只用本季": evaluate(folds, InseasonParams(0.0, 0.0, chosen.minutes_half_life, 0.0)),
    }
    means = {name: df[list(METRICS)].mean() for name, df in runs.items()}
    summary = pd.DataFrame([{"方法": name, **{m: float(v[m]) for m in METRICS}} for name, v in means.items()])
    verdict = {m: bool(means["B（選定）"][m] < means["只用季前"][m] and means["B（選定）"][m] < means["只用本季"][m])
               for m in METRICS}
    detail = runs["B（選定）"][["season", "as_of"]].astype(str)
    for name, df in runs.items():
        for m in METRICS:
            detail[f"{m}｜{name}"] = df[m].to_numpy()

    report_path = report_dir / f"{run_date.isoformat()}-inseason-backtest.md"
    block = {"lambda": chosen.lam, "minutes_m0": chosen.minutes_m0, "minutes_half_life": chosen.minutes_half_life,
             "games_g0": chosen.games_g0, "report": str(report_path.relative_to(params_path.parent.parent))}
    passed = all(verdict.values())
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_report(stages={"minutes": minutes_grid, "rates": rates_grid, "games": games_grid},
                                         summary=summary, detail=detail, verdict=verdict, block=block, targets=targets))
    if passed:
        params_path.write_text(json.dumps(raw | {"inseason": block}, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    return block, passed, report_path
