import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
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
        actual={d: dict(rows) for d in days}, team_at={w[c]: dict.fromkeys(ids, "1") for w in weeks for c in bmx.CHECKPOINTS},
        tau2=np.ones(C))


def test_league_samples_perfect_projection_beats_baseline(monkeypatch):
    out = bmx.league_samples(tiny_season(monkeypatch), np.random.default_rng(0))
    assert set(out) == set(bmx.CHECKPOINTS)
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
    assert text.count("## 本週勝率：") == 2


def _params(tmp_path):
    params = tmp_path / "projections" / "params.json"
    params.parent.mkdir()
    params.write_text(json.dumps({"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season",
                                                 "age_adjust": False, "games_k": 41.0}, "valuation": {"method": "g"},
                                  "moves": {"variance_scale": 3.0, "report": "r.md"}}))
    return params


def _stub(monkeypatch, sims):
    """每次呼叫 league_samples 依序回傳 sims 中的 {檢查點: (z, actual)}。"""
    for name in ("load_games", "load_bios", "load_player_weeks", "load_schedule", "load_fantasy_weeks"):
        monkeypatch.setattr(bmx.wh, name, lambda c: None)
    monkeypatch.setattr(bmx.wh, "load_openers", lambda c: {2025: date(2024, 10, 22), 2026: date(2025, 10, 21)})
    monkeypatch.setattr(bmx.wh, "load_week_counts", lambda c: {2025: 25, 2026: 25})
    monkeypatch.setattr(bmx, "season_inputs", lambda *a: None)
    it = iter(sims)
    monkeypatch.setattr(bmx, "league_samples", lambda season, rng: next(it))


def _overconfident(seed: int, n: int = 3000, true_k: float = 3.0, shared: bool = False):
    """n 組配對 × 11 類，實際勝率 ＝ Φ(z / √true_k)：k = 1 時預測過度極端。
    shared 為真時同一組配對的 11 類共用同一個亂數（類別完全正相關）：各類的勝率仍準，但本週勝負不再是獨立加總。"""
    rng = np.random.default_rng(seed)
    z = rng.normal(0, 2.0, (n, C))
    u = rng.uniform(size=(n, 1) if shared else (n, C))
    return z, (u < norm.cdf(z / np.sqrt(true_k))).astype(float)


def test_week_outcomes_counts_wins_against_losses():
    actual = np.array([[1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0],
                       [1, 1, 1, 1, 1, 0.5, 0, 0, 0, 0, 0],
                       [1, 1, 1, 1, 1, 0.5, 0.5, 0.5, 0, 0, 0],
                       [1, 1, 1, 1, 0.5, 0.5, 0, 0, 0, 0, 0]], dtype=float)
    assert bmx.week_outcomes(actual).tolist() == [1.0, 0.5, 1.0, 0.0]


def test_run_backtest_matchup_picks_k_and_writes_block(monkeypatch, tmp_path):
    params = _params(tmp_path)
    _stub(monkeypatch, [{0: _overconfident(1), 3: _overconfident(2)}, {0: _overconfident(3), 3: _overconfident(4)}])
    summary, passed, report = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params, date(2026, 10, 4),
                                                       (2025, 2026), leagues=1)
    assert passed and summary["variance_scale"] in (2.5, 3.0, 4.0)
    saved = json.loads(params.read_text())
    assert saved["matchup"] == {"variance_scale": summary["variance_scale"],
                                "report": "docs/backtests/2026-10-04-matchup-calibration.md"}
    assert saved["moves"] == {"variance_scale": 3.0, "report": "r.md"} and "projection" in saved
    text = report.read_text()
    assert "跨季檢查" in text and "k ＝ 1" in text and "池化" in text
    assert text.count("## 檢查點：") == 2 and text.count("## 本週勝率：") == 2
    assert summary["category_passed"] and summary["week_passed"] and "- 本週勝率：通過" in text


def test_run_backtest_matchup_leaves_params_untouched_when_failing(monkeypatch, tmp_path):
    params = _params(tmp_path)
    before = params.read_text()
    rng = np.random.default_rng(5)
    bad = (rng.normal(0, 2.0, (3000, C)), (rng.uniform(size=(3000, C)) < 0.5).astype(float))  # z 與結果無關
    _stub(monkeypatch, [{0: bad, 3: bad}, {0: bad, 3: bad}])
    _, passed, _ = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params, date(2026, 10, 4),
                                            (2025, 2026), leagues=1)
    assert not passed and params.read_text() == before


def test_week_bias_fails_even_when_categories_pass(monkeypatch, tmp_path):
    params = _params(tmp_path)
    before = params.read_text()
    _stub(monkeypatch, [{0: _overconfident(1, shared=True), 3: _overconfident(2, shared=True)},
                        {0: _overconfident(3, shared=True), 3: _overconfident(4, shared=True)}])
    summary, passed, report = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params,
                                                       date(2026, 10, 4), (2025, 2026), leagues=1)
    assert summary["category_passed"] and not summary["week_passed"] and not passed
    assert params.read_text() == before
    text = report.read_text()
    assert "## 判定：明顯偏差" in text and "- 類別層級：通過" in text and "- 本週勝率：明顯偏差" in text
    assert "params.json 未更新" in text
