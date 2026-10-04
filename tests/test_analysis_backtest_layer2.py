import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
from scipy.stats import t

from analysis import backtest as bt
from analysis.projection import ProjectionParams
from analysis.simulate import season_data
from analysis.valuation import weekly_variance
from tests.analysis_support import frame, game


def test_summarize():
    s = bt.summarize([0.4, 0.6])
    assert s["mean"] == pytest.approx(0.5)
    assert s["n"] == 2
    assert s["ci_low"] < 0.5 < s["ci_high"]


def test_summarize_uses_student_t():
    values = np.linspace(0.3, 0.7, 12)
    s = bt.summarize(values)
    half = t.ppf(0.975, 11) * values.std(ddof=1) / np.sqrt(12)
    assert s["ci_high"] - s["mean"] == pytest.approx(half)
    assert s["mean"] - s["ci_low"] == pytest.approx(half)


def test_choose_method():
    layer2 = {2025: {"g_vs_z": {"mean": 0.6}, "z_vs_g": {"mean": 0.4}},
              2026: {"g_vs_z": {"mean": 0.5}, "z_vs_g": {"mean": 0.5}}}
    assert bt.choose_method(layer2) == "g"
    layer2[2025]["z_vs_g"]["mean"] = 0.9
    assert bt.choose_method(layer2) == "z"


def _synthetic(n=200, days=14):
    rng = np.random.default_rng(1)
    strength = {f"p{i:03d}": rng.uniform(0.5, 3) for i in range(n)}
    rows = []
    for d in range(days):
        day = date(2025, 10, 20) + timedelta(days=d)
        for pid, s in strength.items():
            rows.append(game(pid, day, 2026, position="GFC"[int(pid[1:]) % 3], week_num=d // 7 + 1,
                             pts=round(10 * s), reb=round(4 * s), ast=round(3 * s), stl=1, blk=1, tov=2,
                             tpm=1, tpa=3, fgm=round(4 * s), fga=9, ftm=2, fta=3, dd=int(s > 2.5)))
    games = frame(rows)
    proj = games.groupby("player_id").mean(numeric_only=True).reset_index()
    proj["position"] = ["GFC"[int(p[1:]) % 3] for p in proj["player_id"]]
    proj["games"] = 70.0
    proj["dd_rate"] = proj["dd"]
    pw = games.groupby(["season", "week_num", "player_id"]).sum(numeric_only=True).reset_index()
    pw["games_played"] = 7
    return games, proj, pw


def test_compare_methods_shape():
    games, proj, pw = _synthetic()
    tau2 = weekly_variance(pw, min_weeks=1)
    out = bt.compare_methods(proj, 2, tau2, season_data(games), seeds=2)
    assert set(out) == {"g_vs_z", "z_vs_g"}
    for v in out.values():
        assert v["n"] == 12
        assert 0 <= v["mean"] <= 1
        assert v["blocked_per_team_week"] >= 0


def test_render_report_contains_sections():
    grid = pd.DataFrame([{"decay": 0.5, "shrink_target": "position", "minutes_basis": "season", "age_adjust": True,
                          **{c: 0.5 for c in bt.CATEGORIES}, "score": 0.5}])
    games_results = pd.DataFrame([{"games_k": 41.0, "rmse": 12.0}])
    layer2 = {2025: {"g_vs_z": bt.summarize([0.55, 0.6]) | {"blocked_per_team_week": 0.1},
                     "z_vs_g": bt.summarize([0.45, 0.4]) | {"blocked_per_team_week": 0.2}}}
    text = bt.render_report(grid=grid, games_results=games_results, strengths={2025: {"r_pts": 100.0}},
                            layer2=layer2, params={"projection": {"decay": 0.5}, "valuation": {"method": "g"}},
                            coverage={"seasons": [2023, 2024, 2025, 2026], "seeds": 20})
    for heading in ("# 回測報告", "## 第 1 層", "## 第 2 層", "## 參數", "## 附錄"):
        assert heading in text
    assert "每隊每週因位置限制坐板凳" in text
    assert "以 12 個順位為獨立樣本" in text


def _league_inputs(seasons=(2023, 2024, 2025, 2026), n=160, days=10):
    rng = np.random.default_rng(3)
    strength = {f"p{i:03d}": rng.uniform(0.5, 3) for i in range(n)}
    rows = []
    for s in seasons:
        start = date(s - 1, 10, 25)
        for d in range(days):
            day = start + timedelta(days=d)
            for pid, st in strength.items():
                rows.append(game(pid, day, s, position="GFC"[int(pid[1:]) % 3], week_num=d // 5 + 1,
                                 pts=round(10 * st), reb=round(4 * st), ast=round(3 * st), stl=1, blk=1, tov=2,
                                 tpm=1, tpa=3, fgm=round(4 * st), fga=9, ftm=2, fta=3, dd=int(st > 2.5)))
    games = frame(rows)
    pw = games.groupby(["season", "week_num", "player_id"]).sum(numeric_only=True).reset_index()
    pw["games_played"] = 5
    openers = {s: date(s - 1, 10, 25) for s in seasons}
    weeks = {s: 2 for s in seasons}
    return games, pd.DataFrame(columns=["player_id", "birth_date"]), openers, weeks, pw


def _patch_loaders(monkeypatch, games, bios, openers, weeks, pw):
    monkeypatch.setattr(bt.wh, "load_games", lambda conn: games)
    monkeypatch.setattr(bt.wh, "load_bios", lambda conn: bios)
    monkeypatch.setattr(bt.wh, "load_openers", lambda conn: openers)
    monkeypatch.setattr(bt.wh, "load_week_counts", lambda conn: weeks)
    monkeypatch.setattr(bt.wh, "load_player_weeks", lambda conn: pw)


def test_run_backtest_writes_report_and_params(monkeypatch, tmp_path):
    _patch_loaders(monkeypatch, *_league_inputs())
    params_path = tmp_path / "projections" / "params.json"
    params = bt.run_backtest(None, tmp_path / "docs" / "backtests", params_path, date(2026, 10, 3),
                             seeds=1, targets=(2026,))
    report = tmp_path / "docs" / "backtests" / "2026-10-03-backtest.md"
    assert report.exists() and params_path.exists()
    raw = params_path.read_text()
    loaded = json.loads(raw)
    assert loaded == params
    assert raw == json.dumps(loaded, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    assert params["report"] == "docs/backtests/2026-10-03-backtest.md"
    assert ProjectionParams(**params["projection"])
    assert params["valuation"]["method"] in ("g", "z")
    assert "replacement_delta" not in params["valuation"]


def test_run_backtest_keeps_replacement_delta(monkeypatch, tmp_path):
    _patch_loaders(monkeypatch, *_league_inputs())
    params_path = tmp_path / "projections" / "params.json"
    params_path.parent.mkdir()
    params_path.write_text(json.dumps({"valuation": {"method": "z", "replacement_delta": 0.8},
                                       "matchup": {"variance_scale": 2.5, "week_spread": 0.5}}))
    params = bt.run_backtest(None, tmp_path / "docs" / "backtests", params_path, date(2026, 10, 3),
                             seeds=1, targets=(2026,))
    assert params["valuation"]["replacement_delta"] == 0.8
    assert "matchup" not in params
    assert json.loads(params_path.read_text()) == params


def test_kept_valuation_ignores_missing_or_unreadable_params(tmp_path):
    path = tmp_path / "params.json"
    assert bt.kept_valuation(path) == {}
    for text in ("not json", "[]", json.dumps({"projection": {}}), json.dumps({"valuation": {"method": "g"}})):
        path.write_text(text)
        assert bt.kept_valuation(path) == {}
    path.write_text(json.dumps({"valuation": {"method": "g", "replacement_delta": 0.8}}))
    assert bt.kept_valuation(path) == {"replacement_delta": 0.8}


def test_run_backtest_fails_fast_on_missing_week_counts(monkeypatch, tmp_path):
    games, bios, openers, weeks, pw = _league_inputs()
    _patch_loaders(monkeypatch, games, bios, openers, {}, pw)

    def boom(*a, **k):
        raise AssertionError("run_layer1 should not be reached")

    monkeypatch.setattr(bt, "run_layer1", boom)
    with pytest.raises(ValueError, match="week_counts"):
        bt.run_backtest(None, tmp_path / "docs", tmp_path / "projections" / "params.json", date(2026, 10, 3),
                        seeds=1, targets=(2026,))
