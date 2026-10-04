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


def win_win_state():
    def only(**kw):
        v = [0.0] * C
        for cat, amount in kw.items():
            v[CATEGORIES.index(cat)] = amount
        return v

    # A 只有籃板、B 只有助攻：互換一人後兩隊都更平均，對第三隊 C 都變好（雙贏）
    x = pd.DataFrame({"a1": only(reb=2), "a2": only(reb=2), "b1": only(ast=2), "b2": only(ast=2), "c1": [0.0] * C,
                      "f": only(stl=0.5)}).T
    x.columns = list(CATEGORIES)
    return moves.LeagueState(x=x, dollars=pd.Series({"a1": 5.0, "a2": 5.0, "b1": 8.0, "b2": 12.0, "c1": 1.0, "f": 0.0}),
                             teams={"A": ["a1", "a2"], "B": ["b1", "b2"], "C": ["c1"]}, me="A", free_agents=["f"],
                             tau2=np.ones(C), variance_scale=2.5, source="B 季中快照 2026-11-03", missing=[("ghost", "B")])


def test_render_report_sections():
    names = pd.Series({"a1": "Alpha", "a2": "Apex", "b1": "Bravo", "b2": "Brick", "c1": "Charlie", "f": "Foxtrot",
                       "ghost": "Ghost"})
    m = moves.compute(win_win_state(), True)
    text = moves.render_report(m, names, date(2026, 11, 4))
    for expected in ("# 2026-11-04 Waiver 與交易建議", "B 季中快照 2026-11-03", "league/rosters.csv 有未 commit 的修改",
                     "- 波動倍數 k：2.5", "## 我隊目前戰力", "## Waiver 建議", "## 雙贏交易（對方 ΔE ≥ 0、金額差 ≤ +$10）", "## 名單上找不到預測的球員",
                     "Ghost（B，ghost）"):
        assert expected in text
    assert "## 交易建議" not in text
    assert text.index("## 雙贏交易（對方 ΔE ≥ 0、金額差 ≤ +$10）") < text.index("## 接近等值的交易（金額差 ≤ +$5）") < text.index("## 名單上找不到預測的球員")
    header = "| 對象 | 給出 | 收到 | 補入 | 丟掉 | ΔE | 對方 ΔE | 改善最多 | 變差最多 | 金額差 |"
    assert text.count(header) == 2
    win = text.split("## 雙贏交易")[1].split("## 接近等值")[0]
    near = text.split("## 接近等值的交易（金額差 ≤ +$5）")[1].split("## 名單上")[0]
    r = m.win_win.iloc[0]
    assert f"| {r.delta:+.3f} | {r.opp_delta:+.3f} |" in win and "Brick" in win and "Bravo" in win
    assert "Bravo" in near and "Brick" not in near  # b2 金額差 +7 超過 +$5 門檻（但在雙贏的 +$10 內）


def test_render_report_empty_trade_tables():
    text = moves.render_report(moves.compute(small_state(), False), pd.Series(dtype=str), date(2026, 11, 4))
    win = text.split("## 雙贏交易")[1].split("## 接近等值")[0]
    near = text.split("## 接近等值的交易（金額差 ≤ +$5）")[1].split("## 名單上")[0]
    assert "（沒有雙贏的交易）" in win  # 只有兩隊時一方變好另一方必變差
    assert "（沒有能提升的交易）" in near  # b1 金額差 +8 超過門檻


def test_compute_cuts_both_tables_from_the_full_pool():
    rng = np.random.default_rng(1)
    teams = {t: [f"{t}{i}" for i in range(6)] for t in "ABC"}
    ids = [p for v in teams.values() for p in v] + ["f"]
    x = pd.DataFrame(rng.normal(0, 3, (len(ids), C)), index=ids, columns=list(CATEGORIES))
    s = moves.LeagueState(x=x, dollars=pd.Series(rng.uniform(0, 30, len(ids)), index=ids), teams=teams, me="A",
                          free_agents=["f"], tau2=np.ones(C) * 20, variance_scale=2.0, source="t", missing=[])
    m = moves.compute(s, False)
    e, cats = moves.current(s)
    assert m.state is s and m.expected_wins == e and m.category_rates.equals(cats) and m.rosters_dirty is False
    assert m.waiver.equals(moves.waiver(s))
    pool = moves._trade_pool(s)
    keys = ["team", "give", "get", "delta", "opp_delta", "dollar_diff"]
    win = pool[(pool["opp_delta"] >= 0) & (pool["dollar_diff"] <= moves.WIN_WIN_MAX_GAIN)].drop_duplicates(["team", "get"]).head(moves.TRADE_TOP).reset_index(drop=True)
    near = pool[pool["dollar_diff"] <= moves.NEAR_EVEN_MAX].drop_duplicates(["team", "get"]).head(moves.TRADE_TOP).reset_index(drop=True)
    assert len(win) > 0 and len(near) > 0
    assert m.win_win[keys].equals(win[keys]) and m.near_even[keys].equals(near[keys])
    # 先篩選再去重：有些（對象, 收到）我方 ΔE 最大的給法讓對方變差，但另一種給法雙贏，仍要列在雙贏表
    best = {(r.team, r.get): r for r in pool.drop_duplicates(["team", "get"]).itertuples(index=False)}
    rescued = [r for r in m.win_win.itertuples(index=False) if best[(r.team, r.get)].opp_delta < 0]
    assert rescued and all(r.opp_delta >= 0 and r.give != best[(r.team, r.get)].give for r in rescued)
    assert list(m.win_win.columns) == list(m.near_even.columns) == moves.TRADE_COLUMNS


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
        return moves.RunResult(True, "wrote moves for 12 teams for season 2027 from B 季中快照 2026-11-03: A E = 5.50", m, 12)

    _cli_env(monkeypatch, tmp_path, fake_run)
    result = runner.invoke(cli.app, ["moves", "--season", "2027"])
    assert result.exit_code == 0, result.output
    assert seen == {"season": 2027, "paths": (cli.PARAMS_PATH, cli.ROSTERS_PATH, cli.LEAGUE_PATH)}
    report = (tmp_path / "moves_2026-11-04.md").read_text()
    assert "Foxtrot" in report and "- 我隊：A" in report
    assert "wrote moves for 12 teams" in result.output and "每週預期勝類數" in result.output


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
