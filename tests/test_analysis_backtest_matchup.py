import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

from analysis import backtest_matchup as bmx
from analysis.categories import CATEGORIES, STAT_COLUMNS
from analysis.lineup import eligible
from tests.analysis_support import frame, game

C, S = len(CATEGORIES), len(STAT_COLUMNS)
START = date(2025, 10, 20)


def tiny_season(monkeypatch, projected_scale: float = 1.0) -> bmx.SeasonInputs:
    """4 隊 × 3 人、2 週；每人每天都上場、實際數據固定，每場預測 ＝ 實際 × projected_scale。"""
    monkeypatch.setattr(bmx, "TEAMS", 4)
    monkeypatch.setattr(bmx, "ROSTER_SIZE", 3)
    ids = [f"p{i:02d}" for i in range(12)]
    rows = {}
    for i, p in enumerate(ids):
        v = np.zeros(S)
        for c, val in {"pts": i + 1, "reb": (i * 7) % 12 + 1, "ast": (i * 5) % 12 + 1, "fgm": 4, "fga": 10}.items():
            v[STAT_COLUMNS.index(c)] = val
        rows[p] = v
    stats = pd.DataFrame(rows, index=list(STAT_COLUMNS)).T * projected_scale
    weeks = [[START + timedelta(days=7 * w + d) for d in range(7)] for w in range(2)]
    days = [d for week in weeks for d in week]
    return bmx.SeasonInputs(
        ranked=ids, stats=stats, games=pd.Series(82.0, index=ids), rank={p: float(i) for i, p in enumerate(ids)},
        eligibility={p: eligible("PG,SG,SF,PF,C") for p in ids}, weeks=weeks, playing={d: {"1"} for d in days},
        actual={d: dict(rows) for d in days},
        team_at={w[c]: dict.fromkeys(ids, "1") for w in weeks for c in bmx.WEEK_CHECKPOINTS}, tau2=np.ones(C))


def test_league_samples_perfect_projection_beats_baseline(monkeypatch):
    out = bmx.league_samples(tiny_season(monkeypatch), np.random.default_rng(0))
    assert set(out) == set(bmx.WEEK_CHECKPOINTS) == set(range(7)) and set(bmx.CHECKPOINTS) <= set(out)
    for z, actual in out.values():
        assert z.shape == actual.shape == (2 * 2, C)  # 2 週 × 2 組，每組 11 類
        brier, base = np.mean((norm.cdf(z) - actual) ** 2), np.mean((0.5 - actual) ** 2)
        assert brier < base
        week = bmx.week_outcomes(actual)
        assert np.mean((bmx.week_win_prob(norm.cdf(z)) - week) ** 2) < np.mean((0.5 - week) ** 2)


def test_checkpoint_after_three_days_uses_actual(monkeypatch):
    out = bmx.league_samples(tiny_season(monkeypatch, projected_scale=0.0), np.random.default_rng(0))
    assert (out[0][0] == 0).all()  # 預測全為 0：週初沒有資訊
    assert (out[3][0] != 0).any()  # 前 3 天的實際數據已拉開差距
    assert (out[6][0] != 0).any()  # 最後一天開始前：前 6 天用實際


def test_season_inputs_rejects_weeks_that_are_not_seven_days():
    weeks = pd.DataFrame({"season": [2026, 2026], "week_num": [1, 2], "start_date": [START, START + timedelta(days=7)],
                          "end_date": [START + timedelta(days=6), START + timedelta(days=12)]})  # 第 2 週只有 6 天
    with pytest.raises(ValueError, match="not 7 days"):
        bmx.season_inputs(None, None, START, 2026, None, 20, None, None, weeks)


def test_run_backtest_matchup_end_to_end(monkeypatch, tmp_path):
    params = tmp_path / "projections" / "params.json"
    params.parent.mkdir()
    params.write_text(json.dumps({"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season",
                                                 "age_adjust": False, "games_k": 41.0}, "valuation": {"method": "g"}}))
    ids = [f"p{i:03d}" for i in range(200)]
    proj = pd.DataFrame({"player_id": ids, "games": 20.0, "minutes": 30.0, "position": "G", "adjusted": False})
    rng = np.random.default_rng(0)
    for c in ("fga", "fta", "tpa", "pts", "reb", "ast", "stl", "blk", "tov"):
        proj[c] = rng.uniform(0.5, 10.0, 200)
    proj["fgm"], proj["ftm"], proj["tpm"] = proj["fga"] * 0.45, proj["fta"] * 0.8, proj["tpa"] * 0.35
    proj["dd_rate"] = rng.uniform(0, 0.5, 200)
    days = [START + timedelta(days=d) for d in range(7)]
    games = frame([game(p, date(2025, 4, 1), 2025, position="F") for p in ids] +
                  [game(p, d, 2026, pts=int(proj.loc[i, "pts"] * 2), reb=i % 9) for i, p in enumerate(ids) for d in days])
    monkeypatch.setattr(bmx, "LEAGUES", 2)
    monkeypatch.setattr(bmx.wh, "load_games", lambda c: games)
    monkeypatch.setattr(bmx.wh, "load_bios", lambda c: pd.DataFrame())
    monkeypatch.setattr(bmx.wh, "load_openers", lambda c: {2026: START})
    monkeypatch.setattr(bmx.wh, "load_week_counts", lambda c: {2026: 20})
    monkeypatch.setattr(bmx.wh, "load_player_weeks", lambda c: pd.DataFrame({"season": [2025]}))
    monkeypatch.setattr(bmx.wh, "load_schedule", lambda c: pd.DataFrame({"season": 2026, "game_date": days, "team_id": "1"}))
    monkeypatch.setattr(bmx.wh, "load_fantasy_weeks", lambda c: pd.DataFrame(
        {"season": [2026], "week_num": [1], "start_date": [days[0]], "end_date": [days[-1]]}))
    monkeypatch.setattr(bmx, "project", lambda *a, **k: proj)
    monkeypatch.setattr(bmx, "weekly_variance", lambda window: dict.fromkeys(CATEGORIES, 1.0))
    monkeypatch.setattr(bmx, "game_variance", lambda window: np.ones(C))
    summary, passed, report = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params, date(2026, 10, 4),
                                                       (2026,))
    text = report.read_text()
    assert report.name == "2026-10-04-matchup-calibration.md" and "週初（全部用預測）" in text and "第 4 天開始前" in text
    assert summary["variance_scale"] in bmx.K_GRID and summary["passed"] is passed
    assert ("matchup" in json.loads(params.read_text())) is passed
    assert passed is (summary["category_passed"] and summary["week_passed"])
    assert text.count("## 本週勝率：") == 7 and "## 各放寬係數 a 的本週勝率池化 Brier" in text
    assert summary["week_spread"] in bmx.WEEK_SPREAD_GRID


def _params(tmp_path):
    params = tmp_path / "projections" / "params.json"
    params.parent.mkdir()
    params.write_text(json.dumps({"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season",
                                                 "age_adjust": False, "games_k": 41.0}, "valuation": {"method": "g"},
                                  "moves": {"variance_scale": 3.0, "report": "r.md"}}))
    return params


def _stub(monkeypatch, sims):
    """每次呼叫 league_samples 依序回傳 sims 中的 {檢查點: (z, actual)}（WEEK_CHECKPOINTS 每個都要有）。"""
    for name in ("load_games", "load_bios", "load_player_weeks", "load_schedule", "load_fantasy_weeks"):
        monkeypatch.setattr(bmx.wh, name, lambda c: None)
    monkeypatch.setattr(bmx.wh, "load_openers", lambda c: {2025: date(2024, 10, 22), 2026: date(2025, 10, 21)})
    monkeypatch.setattr(bmx.wh, "load_week_counts", lambda c: {2025: 25, 2026: 25})
    monkeypatch.setattr(bmx, "season_inputs", lambda *a: None)
    it = iter(sims)
    monkeypatch.setattr(bmx, "league_samples", lambda season, rng: next(it))


def _overconfident(seed: int, c: int = 0, n: int = 3000, true_k: float = 3.0, shared: bool = False, rho: float = 0.0):
    """n 組配對 × 11 類，各類實際勝率 ＝ Φ(z / √true_k)：k = 1 時預測過度極端。
    shared 為真時同一組配對的 11 類共用同一個亂數（類別完全正相關）：各類的勝率仍準，但本週勝負不再是獨立加總。
    rho > 0 時 11 類共用一個占變異 rho × f² 的整隊衝擊（f ＝ 檢查點 c 尚未發生的天數比例）：各類勝率仍準，
    但越接近週初，本週勝負越比獨立加總難預測（amendment spec §3.1a 的情境）。"""
    rng = np.random.default_rng(seed)
    z = rng.normal(0, 2.0, (n, C))
    if shared:
        return z, (rng.uniform(size=(n, 1)) < norm.cdf(z / np.sqrt(true_k))).astype(float)
    r = rho * ((bmx.WEEK_DAYS - c) / bmx.WEEK_DAYS) ** 2
    latent = z / np.sqrt(true_k) + np.sqrt(r) * rng.normal(size=(n, 1)) + np.sqrt(1 - r) * rng.normal(size=(n, C))
    return z, (latent > 0).astype(float)


def _season(seed: int, **kw) -> dict:
    """一季的 league_samples 替身：WEEK_CHECKPOINTS 每個檢查點各一組 _overconfident。"""
    return {c: _overconfident(seed + c, c, **kw) for c in bmx.WEEK_CHECKPOINTS}


def test_week_outcomes_counts_wins_against_losses():
    actual = np.array([[1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0],
                       [1, 1, 1, 1, 1, 0.5, 0, 0, 0, 0, 0],
                       [1, 1, 1, 1, 1, 0.5, 0.5, 0.5, 0, 0, 0],
                       [1, 1, 1, 1, 0.5, 0.5, 0, 0, 0, 0, 0]], dtype=float)
    assert bmx.week_outcomes(actual).tolist() == [1.0, 0.5, 1.0, 0.0]


def test_run_backtest_matchup_picks_k_and_writes_block(monkeypatch, tmp_path):
    params = _params(tmp_path)
    _stub(monkeypatch, [_season(0), _season(100)])  # 類別之間獨立：不需要放寬
    summary, passed, report = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params, date(2026, 10, 4),
                                                       (2025, 2026), leagues=1)
    assert passed and summary["variance_scale"] in (2.5, 3.0, 4.0) and summary["week_spread"] == 0.0
    saved = json.loads(params.read_text())
    assert saved["matchup"] == {"variance_scale": summary["variance_scale"], "week_spread": 0.0,
                                "report": "docs/backtests/2026-10-04-matchup-calibration.md"}
    assert saved["moves"] == {"variance_scale": 3.0, "report": "r.md"} and "projection" in saved
    text = report.read_text()
    assert "跨季檢查" in text and "k ＝ 1" in text and "池化" in text
    assert text.count("## 檢查點：") == 2 and text.count("## 本週勝率：") == 7 and "選定 a ＝ 0.0" in text
    assert "第 7 天開始前（前 6 天用實際）" in text
    assert summary["category_passed"] and summary["week_passed"] and "- 本週勝率：通過" in text


def test_run_backtest_matchup_leaves_params_untouched_when_failing(monkeypatch, tmp_path):
    params = _params(tmp_path)
    before = params.read_text()
    rng = np.random.default_rng(5)
    bad = (rng.normal(0, 2.0, (3000, C)), (rng.uniform(size=(3000, C)) < 0.5).astype(float))  # z 與結果無關
    _stub(monkeypatch, [dict.fromkeys(bmx.WEEK_CHECKPOINTS, bad), dict.fromkeys(bmx.WEEK_CHECKPOINTS, bad)])
    _, passed, _ = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params, date(2026, 10, 4),
                                            (2025, 2026), leagues=1)
    assert not passed and params.read_text() == before


def test_week_bias_fails_even_when_categories_pass(monkeypatch, tmp_path):
    params = _params(tmp_path)
    before = params.read_text()
    _stub(monkeypatch, [_season(0, shared=True), _season(100, shared=True)])  # 任何 a 都救不回來
    summary, passed, report = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params,
                                                       date(2026, 10, 4), (2025, 2026), leagues=1)
    assert summary["category_passed"] and not summary["week_passed"] and not passed
    assert params.read_text() == before
    text = report.read_text()
    assert "## 判定：明顯偏差" in text and "- 類別層級：通過" in text and "- 本週勝率：明顯偏差" in text
    assert "params.json 未更新" in text


def test_week_spread_fixes_overconfident_week_start(monkeypatch, tmp_path):
    # 整隊衝擊隨 f² 變大：a ＝ 0 時週初明顯偏差；選出的 a 讓 7 個檢查點都通過，並寫入 week_spread
    params = _params(tmp_path)
    _stub(monkeypatch, [_season(0, rho=0.6), _season(100, rho=0.6)])
    summary, passed, report = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params,
                                                       date(2026, 10, 4), (2025, 2026), leagues=1)
    assert passed and summary["week_spread"] >= 1.5
    assert json.loads(params.read_text())["matchup"]["week_spread"] == summary["week_spread"]
    assert f"選定 a ＝ {summary['week_spread']}" in report.read_text()


def test_without_spread_the_same_samples_fail(monkeypatch, tmp_path):
    params = _params(tmp_path)
    before = params.read_text()
    monkeypatch.setattr(bmx, "WEEK_SPREAD_GRID", (0.0,))
    _stub(monkeypatch, [_season(0, rho=0.6), _season(100, rho=0.6)])
    summary, passed, report = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params,
                                                       date(2026, 10, 4), (2025, 2026), leagues=1)
    assert summary["category_passed"] and not summary["week_passed"] and not passed
    assert params.read_text() == before
    assert "## 本週勝率：週初（全部用預測）（k_W ＝" in report.read_text()


def test_best_spread_ties_pick_the_smallest():
    # z 全為 0：任何 a 的 W 都是 0.5，Brier 相同，取最小的 a
    rng = np.random.default_rng(0)
    samples = {2026: {c: (np.zeros((50, C)), rng.integers(0, 2, (50, C)).astype(float)) for c in bmx.WEEK_CHECKPOINTS}}
    assert bmx._best_spread(samples, [2026], 2.5) == 0.0
