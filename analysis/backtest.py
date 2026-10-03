"""兩層回測（spec §4.6、§5.5）、報告與 params.json。"""
from dataclasses import asdict, replace

import numpy as np
import pandas as pd

from analysis.categories import CATEGORIES, PCT
from analysis.projection import GAMES_KS, ProjectionParams, project, projection_grid

BACKTEST_TARGETS = (2025, 2026)
EVAL_MINUTES = 500
COUNT_PRED = {"tpm": "tpm", "pts": "pts", "reb": "reb", "ast": "ast", "stl": "stl", "blk": "blk", "tov": "tov", "dd": "dd_rate"}


def standardized_rmse(pred, actual, weights) -> float:
    pred, actual, w = (np.asarray(x, dtype=float) for x in (pred, actual, weights))
    w = w / w.sum()
    rmse = np.sqrt((w * (pred - actual) ** 2).sum())
    mean = (w * actual).sum()
    sd = np.sqrt((w * (actual - mean) ** 2).sum())
    return float(rmse / sd) if sd > 0 else float(rmse)


def per_game_errors(proj: pd.DataFrame, games: pd.DataFrame, target_season: int) -> dict[str, float]:
    actual = games[games["season"] == target_season]
    tot = actual.groupby("player_id").sum(numeric_only=True)
    gp = actual.groupby("player_id").size()
    p = proj.set_index("player_id")
    ids = tot.index[(tot["minutes"] >= EVAL_MINUTES) & tot.index.isin(p.index)]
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
