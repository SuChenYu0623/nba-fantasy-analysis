from contextlib import nullcontext
from datetime import date

import numpy as np
import pandas as pd
import pytest
from typer.testing import CliRunner

import analysis.cli as cli
from analysis import moves
from analysis.categories import CATEGORIES

C = len(CATEGORIES)
runner = CliRunner()


def small_state():
    x = pd.DataFrame({"a1": [0.0] * C, "b1": [3.0] * C, "f": [2.0] * C}).T
    x.columns = list(CATEGORIES)
    return moves.LeagueState(x=x, dollars=pd.Series({"a1": 1.0, "b1": 9.0, "f": 0.0}), teams={"A": ["a1"], "B": ["b1"]},
                             me="A", free_agents=["f"], tau2=np.ones(C), variance_scale=2.5, source="B 季中快照 2026-11-03", missing=[("ghost", "B")])


def test_render_report_sections():
    s = small_state()
    e, cats = moves.current(s)
    names = pd.Series({"a1": "Alpha", "b1": "Bravo", "f": "Foxtrot", "ghost": "Ghost"})
    text = moves.render_report(s, e, cats, moves.waiver(s), moves.trades(s), moves.trades(s, max_dollar_gain=moves.NEAR_EVEN_MAX), names, date(2026, 11, 4), True)
    for expected in ("# 2026-11-04 Waiver 與交易建議", "B 季中快照 2026-11-03", "league/rosters.csv 有未 commit 的修改",
                     "- 波動倍數 k：2.5", "## 我隊目前戰力", "## Waiver 建議", "Foxtrot", "## 交易建議", "Bravo", "## 名單上找不到預測的球員", "Ghost（B，ghost）"):
        assert expected in text
    assert text.index("## 交易建議") < text.index("## 接近等值的交易（金額差 ≤ +$5）") < text.index("## 名單上找不到預測的球員")
    near = text.split("## 接近等值的交易（金額差 ≤ +$5）")[1].split("## 名單上")[0]
    assert "Bravo" not in near and "（沒有能提升的交易）" in near  # b1 金額差 +8 超過門檻


def test_moves_command_writes_report(monkeypatch, tmp_path):
    s = small_state()
    monkeypatch.setattr(cli, "connect", lambda: nullcontext(object()))
    monkeypatch.setattr(cli, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(cli, "PARAMS_PATH", tmp_path / "params.json")
    (tmp_path / "params.json").write_text('{"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season", '
                                          '"age_adjust": false}, "valuation": {"method": "g"}, "moves": {"variance_scale": 2.5}}')
    monkeypatch.setattr(cli.wh, "load_players", lambda c: pd.DataFrame({"player_id": ["a1", "b1", "f"],
                                                                         "display_name": ["Alpha", "Bravo", "Foxtrot"]}))
    monkeypatch.setattr(cli, "load_league", lambda r, l, known: object())
    monkeypatch.setattr(cli.moves, "load_state", lambda conn, season, league, method, k: s)
    monkeypatch.setattr(cli, "today_et", lambda: date(2026, 11, 4))
    monkeypatch.setattr(cli, "_rosters_dirty", lambda: False)
    result = runner.invoke(cli.app, ["moves", "--season", "2027"])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "moves_2026-11-04.md").exists()
    assert "每週預期勝類數" in result.output


def test_moves_command_reports_league_errors(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "connect", lambda: nullcontext(object()))
    monkeypatch.setattr(cli, "PARAMS_PATH", tmp_path / "params.json")
    (tmp_path / "params.json").write_text('{"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season", '
                                          '"age_adjust": false}, "valuation": {"method": "g"}, "moves": {"variance_scale": 2.0}}')
    monkeypatch.setattr(cli.wh, "load_players", lambda c: pd.DataFrame({"player_id": [], "display_name": []}))
    monkeypatch.setattr(cli, "ROSTERS_PATH", tmp_path / "none.csv")
    result = runner.invoke(cli.app, ["moves", "--season", "2027"])
    assert result.exit_code == 1 and "不存在" in result.output and "Traceback" not in result.output


def test_moves_command_requires_moves_block(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "PARAMS_PATH", tmp_path / "params.json")
    block = ('{"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season", "age_adjust": false}, '
             '"valuation": {"method": "g"}%s}')
    (tmp_path / "params.json").write_text(block % "")
    result = runner.invoke(cli.app, ["moves", "--season", "2027"])
    assert result.exit_code == 1 and "沒有 moves 區塊" in result.output and "Traceback" not in result.output
    (tmp_path / "params.json").write_text(block % ', "moves": {"report": "x"}')
    result = runner.invoke(cli.app, ["moves", "--season", "2027"])
    assert result.exit_code == 1 and "params.json is invalid" in result.output and "Traceback" not in result.output


def test_load_variance_scale_requires_positive_finite_number(tmp_path):
    path = tmp_path / "params.json"
    for bad in ("0", "-1.5", "NaN", "Infinity"):
        path.write_text('{"moves": {"variance_scale": %s}}' % bad)
        with pytest.raises(ValueError, match="moves.variance_scale must be a positive number"):
            cli.load_variance_scale(path)
    path.write_text('{"moves": {"variance_scale": 3}}')
    assert cli.load_variance_scale(path) == 3.0


def test_rosters_dirty_is_false_when_git_is_missing(monkeypatch):
    def no_git(*a, **kw):
        raise FileNotFoundError("git")

    monkeypatch.setattr(cli.subprocess, "run", no_git)
    assert cli._rosters_dirty() is False
