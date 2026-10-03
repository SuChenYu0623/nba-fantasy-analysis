import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from analysis import backtest_moves as bm
from analysis.categories import CATEGORIES, STAT_COLUMNS

S = len(STAT_COLUMNS)


def totals(**kw) -> np.ndarray:
    v = np.zeros(S)
    for k, val in kw.items():
        v[STAT_COLUMNS.index(k)] = val
    return v


def test_outcomes_pct_turnovers_and_ties():
    a = totals(fgm=5, fga=10, tov=2, pts=30)
    b = totals(fgm=6, fga=10, tov=3, pts=30)
    out = dict(zip(CATEGORIES, bm.outcomes(a, b)))
    assert out["fg_pct"] == 0.0 and out["tov"] == 1.0 and out["pts"] == 0.5
    assert out["ft_pct"] == 0.5  # 雙方都沒出手


def test_calibration_perfect_and_flagged():
    rng = np.random.default_rng(0)
    pred = rng.uniform(0, 1, 20000)
    actual = (rng.uniform(0, 1, 20000) < pred).astype(float)
    table, brier, base, passed = bm.calibration(pred, actual)
    assert len(table) == 10 and brier < base and passed
    _, _, _, bad = bm.calibration(rng.uniform(0.8, 1.0, 20000), (rng.uniform(0, 1, 20000) < 0.5).astype(float))
    assert not bad


def _weekly_and_weeks(n_players=40, weeks=3):
    ids = [f"p{i}" for i in range(n_players)]
    weekly = pd.DataFrame({c: np.linspace(1, 3, n_players) for c in
                           ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov", "dd_rate")},
                          index=pd.Index(ids, name="player_id"))
    weekly["fga"] *= 2
    weekly["fta"] *= 2
    weekly["tpa"] *= 3
    rows = []
    for w in range(1, weeks + 1):
        for i, pid in enumerate(ids):
            rows.append({"season": 2026, "week_num": w, "player_id": pid, "games_played": 3,
                         **{c: float(i % 7 + w) for c in STAT_COLUMNS}})
    return weekly, pd.DataFrame(rows)


def test_simulate_league_shapes(monkeypatch):
    monkeypatch.setattr(bm, "TEAMS", 4)
    monkeypatch.setattr(bm, "ROSTER_SIZE", 5)
    weekly, weeks = _weekly_and_weeks()
    pred, actual = bm.simulate_league(weekly, dict.fromkeys(CATEGORIES, 1.0), list(weekly.index), weeks,
                                      np.random.default_rng(1))
    pairs = 4 * 3 // 2
    assert pred.shape == actual.shape == (3 * pairs * len(CATEGORIES),)
    assert ((pred >= 0) & (pred <= 1)).all() and set(np.unique(actual)) <= {0.0, 0.5, 1.0}


def test_run_backtest_moves_writes_report(monkeypatch, tmp_path):
    params = tmp_path / "projections" / "params.json"
    params.parent.mkdir()
    params.write_text(json.dumps({"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season",
                                                 "age_adjust": False, "games_k": 41.0}, "valuation": {"method": "g"}}))
    weekly, weeks = _weekly_and_weeks(200, 3)
    proj = weekly.reset_index().assign(games=20.0, minutes=30.0, position="G", adjusted=False)
    monkeypatch.setattr(bm, "LEAGUES", 2)
    for name in ("load_games", "load_bios"):
        monkeypatch.setattr(bm.wh, name, lambda c: pd.DataFrame())
    monkeypatch.setattr(bm.wh, "load_openers", lambda c: {2026: date(2025, 10, 21)})
    monkeypatch.setattr(bm.wh, "load_week_counts", lambda c: {2026: 20})
    monkeypatch.setattr(bm.wh, "load_player_weeks", lambda c: weeks)
    monkeypatch.setattr(bm, "project", lambda *a, **k: proj)
    monkeypatch.setattr(bm, "weekly_variance", lambda window: dict.fromkeys(CATEGORIES, 1.0))
    summary, passed, report = bm.run_backtest_moves(None, tmp_path / "docs" / "backtests", params, date(2026, 10, 4), (2026,))
    assert report.exists() and "Brier" in report.read_text()
    assert set(summary) >= {"brier", "baseline", "passed"} and summary["passed"] is passed
