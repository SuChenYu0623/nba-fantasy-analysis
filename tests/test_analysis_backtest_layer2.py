import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import backtest as bt
from analysis.simulate import season_data
from analysis.valuation import weekly_variance
from tests.analysis_support import frame, game


def test_summarize():
    s = bt.summarize([0.4, 0.6])
    assert s["mean"] == pytest.approx(0.5)
    assert s["n"] == 2
    assert s["ci_low"] < 0.5 < s["ci_high"]


def test_choose_method():
    layer2 = {2025: {"g_vs_z": {"mean": 0.6}, "z_vs_g": {"mean": 0.4}},
              2026: {"g_vs_z": {"mean": 0.5}, "z_vs_g": {"mean": 0.5}}}
    assert bt.choose_method(layer2) == "g"
    layer2[2025]["z_vs_g"]["mean"] = 0.9
    assert bt.choose_method(layer2) == "z"


def _synthetic(n=200, days=14):
    rng = np.random.default_rng(1)
    strength = {f"p{i:03d}": rng.uniform(0.5, 3) for i in range(n)}
    rows, weeks = [], []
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
