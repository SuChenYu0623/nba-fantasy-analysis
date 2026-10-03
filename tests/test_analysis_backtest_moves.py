import json
from datetime import date

import numpy as np
import pandas as pd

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
    z, actual = bm.simulate_league(weekly, dict.fromkeys(CATEGORIES, 1.0), list(weekly.index), weeks,
                                   np.random.default_rng(1))
    pairs = 4 * 3 // 2
    assert z.shape == actual.shape == (3 * pairs * len(CATEGORIES),)
    assert np.isfinite(z).all() and z.std() > 0 and set(np.unique(actual)) <= {0.0, 0.5, 1.0}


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
    assert set(summary) >= {"brier", "baseline", "passed", "variance_scale"} and summary["passed"] is passed
    assert summary["variance_scale"] in bm.K_GRID
    assert ("moves" in json.loads(params.read_text())) is passed


def _params(tmp_path):
    params = tmp_path / "projections" / "params.json"
    params.parent.mkdir()
    params.write_text(json.dumps({"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season",
                                                 "age_adjust": False, "games_k": 41.0}, "valuation": {"method": "g"}}))
    return params


def _stub_pipeline(monkeypatch, sims):
    """每次呼叫 simulate_league 依序回傳 sims 中的 (z, actual)。"""
    weekly, weeks = _weekly_and_weeks(200, 1)
    proj = weekly.reset_index().assign(games=20.0, minutes=30.0, position="G", adjusted=False)
    for name in ("load_games", "load_bios"):
        monkeypatch.setattr(bm.wh, name, lambda c: pd.DataFrame())
    monkeypatch.setattr(bm.wh, "load_openers", lambda c: {2025: date(2024, 10, 22), 2026: date(2025, 10, 21)})
    monkeypatch.setattr(bm.wh, "load_week_counts", lambda c: {2025: 20, 2026: 20})
    monkeypatch.setattr(bm.wh, "load_player_weeks", lambda c: weeks)
    monkeypatch.setattr(bm, "project", lambda *a, **k: proj)
    monkeypatch.setattr(bm, "weekly_variance", lambda window: dict.fromkeys(CATEGORIES, 1.0))
    it = iter(sims)
    monkeypatch.setattr(bm, "simulate_league", lambda *a, **k: next(it))


def _overconfident(seed: int, n: int = 20000, true_k: float = 3.0):
    """實際勝率 ＝ Φ(z / √true_k)，k = 1 時預測過度極端。"""
    rng = np.random.default_rng(seed)
    z = rng.normal(0, 2.0, n)
    return z, (rng.uniform(size=n) < bm.norm.cdf(z / np.sqrt(true_k))).astype(float)


def test_run_backtest_moves_picks_k_above_one_and_writes_block(monkeypatch, tmp_path):
    params = _params(tmp_path)
    _stub_pipeline(monkeypatch, [_overconfident(1), _overconfident(2)])
    summary, passed, report = bm.run_backtest_moves(None, tmp_path / "docs" / "backtests", params, date(2026, 10, 4),
                                                    (2025, 2026), leagues=1)
    assert passed and summary["variance_scale"] in (2.5, 3.0, 4.0)
    block = json.loads(params.read_text())["moves"]
    assert block == {"variance_scale": summary["variance_scale"], "report": "docs/backtests/2026-10-04-moves-calibration.md"}
    text = report.read_text()
    assert "跨季檢查" in text and "k ＝ 1" in text and "池化 Brier" in text
    assert params.read_text().endswith("}\n") and "projection" in json.loads(params.read_text())


def test_run_backtest_moves_leaves_params_untouched_when_failing(monkeypatch, tmp_path):
    params = _params(tmp_path)
    before = params.read_text()
    rng = np.random.default_rng(3)
    bad = (rng.normal(0, 2.0, 20000), (rng.uniform(size=20000) < 0.5).astype(float))  # z 與結果無關
    _stub_pipeline(monkeypatch, [bad, bad])
    summary, passed, _ = bm.run_backtest_moves(None, tmp_path / "docs" / "backtests", params, date(2026, 10, 4),
                                               (2025, 2026), leagues=1)
    assert not passed and params.read_text() == before


def test_run_backtest_moves_k_one_when_model_is_calibrated(monkeypatch, tmp_path):
    params = _params(tmp_path)
    _stub_pipeline(monkeypatch, [_overconfident(4, true_k=1.0), _overconfident(5, true_k=1.0)])
    summary, passed, _ = bm.run_backtest_moves(None, tmp_path / "docs" / "backtests", params, date(2026, 10, 4),
                                               (2025, 2026), leagues=1)
    assert passed and summary["variance_scale"] == 1.0


def _three_team_league(monkeypatch, *, dominant_pts=None, idle_week=None):
    """3 隊 × 2 人、3 週；回傳 (weekly, season_weeks, ranked, 每隊球員)。dominant_pts：隊 0 的 pts 週量與實際週總量放大。"""
    monkeypatch.setattr(bm, "TEAMS", 3)
    monkeypatch.setattr(bm, "ROSTER_SIZE", 2)
    weekly, weeks = _weekly_and_weeks(n_players=6, weeks=3)
    ranked = list(weekly.index)
    picks = np.random.default_rng(7).choice(np.asarray(ranked), 6, replace=False).reshape(3, 2)
    team0 = set(picks[0])
    if dominant_pts:
        weekly.loc[list(team0), "pts"] = dominant_pts
        weeks.loc[weeks["player_id"].isin(team0), "pts"] = dominant_pts * 10
    if idle_week:
        weeks.loc[weeks["player_id"].isin(team0) & (weeks["week_num"] == idle_week), "games_played"] = 0
    return weekly, weeks, ranked


def test_simulate_league_orientation_dominant_team_is_positive_and_wins(monkeypatch):
    weekly, weeks, ranked = _three_team_league(monkeypatch, dominant_pts=50.0)
    z, actual = bm.simulate_league(weekly, dict.fromkeys(CATEGORIES, 1.0), ranked, weeks, np.random.default_rng(7))
    c = len(CATEGORIES)
    z, actual = z.reshape(-1, c), actual.reshape(-1, c)
    pts = list(CATEGORIES).index("pts")
    pair_idx = np.tile(np.arange(3), 3)  # 每週 3 對：(0,1) (0,2) (1,2)
    with_team0 = pair_idx < 2
    assert (z[with_team0, pts] > 0).all() and (actual[with_team0, pts] == 1.0).all()


def test_simulate_league_excludes_weeks_where_a_team_did_not_play(monkeypatch):
    weekly, weeks, ranked = _three_team_league(monkeypatch, idle_week=2)
    z, actual = bm.simulate_league(weekly, dict.fromkeys(CATEGORIES, 1.0), ranked, weeks, np.random.default_rng(7))
    # 3 週 × 3 對 = 9，第 2 週涉及隊 0 的 2 對被排除
    assert z.shape == actual.shape == (7 * len(CATEGORIES),)


def test_best_k_tie_takes_smaller_k():
    z = np.zeros(10)
    actual = np.full(10, 0.5)
    assert bm._best_k(z, actual) == min(bm.K_GRID)
