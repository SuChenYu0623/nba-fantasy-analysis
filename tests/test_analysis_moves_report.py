from contextlib import nullcontext
from datetime import date

import numpy as np
import pandas as pd
from typer.testing import CliRunner

import analysis.cli as cli
from analysis import moves
from analysis.categories import CATEGORIES
from analysis.league import LeagueError

C = len(CATEGORIES)
runner = CliRunner()


def small_state():
    x = pd.DataFrame({"a1": [0.0] * C, "b1": [3.0] * C, "f": [2.0] * C}).T
    x.columns = list(CATEGORIES)
    return moves.LeagueState(x=x, dollars=pd.Series({"a1": 1.0, "b1": 9.0, "f": 0.0}), teams={"A": ["a1"], "B": ["b1"]},
                             me="A", free_agents=["f"], tau2=np.ones(C), variance_scale=2.5, source="B 季中快照 2026-11-03", missing=[("ghost", "B")])


def test_render_report_sections():
    names = pd.Series({"a1": "Alpha", "b1": "Bravo", "f": "Foxtrot", "ghost": "Ghost"})
    text = moves.render_report(moves.compute(small_state(), True), names, date(2026, 11, 4))
    for expected in ("# 2026-11-04 Waiver 與交易建議", "B 季中快照 2026-11-03", "league/rosters.csv 有未 commit 的修改",
                     "- 波動倍數 k：2.5", "## 我隊目前戰力", "## Waiver 建議", "Foxtrot", "## 交易建議", "Bravo", "## 名單上找不到預測的球員", "Ghost（B，ghost）"):
        assert expected in text
    assert text.index("## 交易建議") < text.index("## 接近等值的交易（金額差 ≤ +$5）") < text.index("## 名單上找不到預測的球員")
    near = text.split("## 接近等值的交易（金額差 ≤ +$5）")[1].split("## 名單上")[0]
    assert "Bravo" not in near and "（沒有能提升的交易）" in near  # b1 金額差 +8 超過門檻


def test_compute_matches_search_functions():
    s = small_state()
    m = moves.compute(s, False)
    e, cats = moves.current(s)
    assert m.state is s and m.expected_wins == e and m.category_rates.equals(cats) and m.rosters_dirty is False
    assert m.waiver.equals(moves.waiver(s)) and m.trades.equals(moves.trades(s))
    assert m.near_even.equals(moves.trades(s, max_dollar_gain=moves.NEAR_EVEN_MAX))


def test_compute_searches_trades_once(monkeypatch):
    calls, pool = [], moves._trade_pool
    monkeypatch.setattr(moves, "_trade_pool", lambda state: calls.append(state.me) or pool(state))
    moves.compute(small_state(), False)
    assert calls == ["A"]


def _cli_env(monkeypatch, tmp_path, run):
    monkeypatch.setattr(cli, "connect", lambda: nullcontext(object()))
    monkeypatch.setattr(cli, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(cli.moves, "run", run)
    monkeypatch.setattr(cli.wh, "load_players", lambda c: pd.DataFrame({"player_id": ["a1", "b1", "f"],
                                                                         "display_name": ["Alpha", "Bravo", "Foxtrot"]}))
    monkeypatch.setattr(cli, "today_et", lambda: date(2026, 11, 4))


def test_moves_command_writes_db_and_report(monkeypatch, tmp_path):
    m = moves.compute(small_state(), False)
    seen = {}

    def fake_run(conn, season, params_path, rosters_path, league_path):
        seen.update(season=season, paths=(params_path, rosters_path, league_path))
        return moves.RunResult(True, "wrote moves run 7 for season 2027", m)

    _cli_env(monkeypatch, tmp_path, fake_run)
    result = runner.invoke(cli.app, ["moves", "--season", "2027"])
    assert result.exit_code == 0, result.output
    assert seen == {"season": 2027, "paths": (cli.PARAMS_PATH, cli.ROSTERS_PATH, cli.LEAGUE_PATH)}
    assert "Foxtrot" in (tmp_path / "moves_2026-11-04.md").read_text()
    assert "wrote moves run 7" in result.output and "每週預期勝類數" in result.output


def test_moves_command_fails_on_skip_or_error_without_report(monkeypatch, tmp_path):
    _cli_env(monkeypatch, tmp_path, lambda *a: moves.RunResult(False, "skipped: league/rosters.csv not found"))
    result = runner.invoke(cli.app, ["moves", "--season", "2027"])
    assert result.exit_code == 1 and "league/rosters.csv not found" in result.output

    def bad(*a):
        raise LeagueError("line 2: unknown player_id x")

    monkeypatch.setattr(cli.moves, "run", bad)
    result = runner.invoke(cli.app, ["moves", "--season", "2027"])
    assert result.exit_code == 1 and "unknown player_id x" in result.output and "Traceback" not in result.output
    assert list(tmp_path.iterdir()) == []
