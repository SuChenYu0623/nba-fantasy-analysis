from contextlib import nullcontext
from datetime import date

import numpy as np
import pandas as pd
import pytest
from typer.testing import CliRunner

import analysis.cli as cli
from analysis import weekly
from analysis.inseason import RunResult
from analysis.projection import PROJECTION_COLUMNS
from analysis.valuation import VALUE_COLUMNS
from tests.analysis_support import frame
from tests.support import truncate_projection
from tests.test_analysis_weekly_store import sample

runner = CliRunner()

PARAMS = ('{"projection": {"decay": 0.5, "shrink_target": "position", "minutes_basis": "season", '
          '"age_adjust": true, "games_k": 41.0}, "valuation": {"method": "z", "replacement_delta": 0.0}}')


def use_db(monkeypatch, conn, tmp_path, params=PARAMS, adjustments=None):
    params_path = tmp_path / "params.json"
    params_path.write_text(params)
    monkeypatch.setattr(cli, "PARAMS_PATH", params_path)
    monkeypatch.setattr(cli, "ADJUSTMENTS_PATH", tmp_path / "adjustments.csv")
    if adjustments is not None:
        (tmp_path / "adjustments.csv").write_text(adjustments)
    monkeypatch.setattr(cli, "connect", lambda: nullcontext(conn))


def test_project_without_params_fails_with_hint(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "PARAMS_PATH", tmp_path / "params.json")
    result = runner.invoke(cli.app, ["project", "--season", "2027"])
    assert result.exit_code != 0
    assert "nba-analysis backtest" in result.output


def test_load_params_roundtrip(tmp_path):
    p = tmp_path / "params.json"
    p.write_text('{"projection": {"decay": 0.5, "shrink_target": "position", "minutes_basis": "season", '
                 '"age_adjust": true, "games_k": 41.0}, "valuation": {"method": "g"}}')
    params, method = cli.load_params(p)
    assert (params.decay, params.age_adjust, params.games_k, method) == (0.5, True, 41.0, "g")


def test_malformed_params_fails_cleanly(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path, params='{"projection": {"decay": 0.5}}')
    for command in ("project", "value"):
        result = runner.invoke(cli.app, [command, "--season", "2027"])
        assert result.exit_code == 1
        assert "params.json is invalid" in result.output
        assert "Traceback" not in result.output


def test_invalid_adjustments_report_every_row(monkeypatch, conn, tmp_path):
    header = "season,player_id,minutes,games,reason,source,updated\n"
    use_db(monkeypatch, conn, tmp_path, adjustments=header + "2027,999,28,,r,s,d\n2027,998,28,,r,s,d\n")
    result = runner.invoke(cli.app, ["project", "--season", "2027"])
    assert result.exit_code == 1
    assert "line 2: unknown player_id 999" in result.output and "line 3: unknown player_id 998" in result.output
    assert "Traceback" not in result.output


def test_missing_season_fails_cleanly(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)
    monkeypatch.setattr(cli, "read_projection", lambda c, s: pd.DataFrame({"player_id": ["1"]}))
    for command in ("project", "value"):
        result = runner.invoke(cli.app, [command, "--season", "2028"])
        assert result.exit_code == 1
        assert "season 2028" in result.output and "nba backfill" in result.output
        assert "Traceback" not in result.output


def test_value_without_replacement_delta_fails_with_hint(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path, params=PARAMS.replace(', "replacement_delta": 0.0', ""))
    result = runner.invoke(cli.app, ["value", "--season", "2027"])
    assert result.exit_code == 1
    assert "nba-analysis calibrate-replacement --season 2027" in result.output
    assert "Traceback" not in result.output
    use_db(monkeypatch, conn, tmp_path, params=PARAMS.replace('"replacement_delta": 0.0', '"replacement_delta": -1'))
    bad = runner.invoke(cli.app, ["value", "--season", "2027"])
    assert bad.exit_code == 1 and "params.json is invalid" in bad.output


def test_value_writes_nothing_when_dollar_check_fails(monkeypatch, conn, tmp_path):
    truncate_projection(conn)
    use_db(monkeypatch, conn, tmp_path)
    proj = pd.DataFrame({"player_id": ["1"]})
    bad = pd.DataFrame([{c: 0.5 for c in VALUE_COLUMNS} | {"player_id": "1", "rank": 1, "method": "z", "dollars": 5.0}])
    monkeypatch.setattr(cli, "read_projection", lambda c, s: proj)
    monkeypatch.setattr(cli.wh, "load_player_weeks", lambda c: pd.DataFrame({"season": [2026]}))
    monkeypatch.setattr(cli.wh, "load_week_counts", lambda c: {2027: 20})
    monkeypatch.setattr(cli, "value_players", lambda *a, **k: bad)
    result = runner.invoke(cli.app, ["value", "--season", "2027"])
    assert result.exit_code == 1
    assert "dollars sum to" in result.output
    assert conn.execute("SELECT count(*) FROM projection.player_value").fetchone() == (0,)


def test_value_writes_per_game_columns(monkeypatch, conn, tmp_path):
    truncate_projection(conn)
    use_db(monkeypatch, conn, tmp_path, params=PARAMS.replace('"replacement_delta": 0.0', '"replacement_delta": 0.8'))
    rng = np.random.default_rng(0)
    ids = [f"p{i:03d}" for i in range(200)]
    proj = pd.DataFrame({"player_id": ids, "games": np.linspace(0, 82, 200)})
    for c in ("fga", "fta", "tpa", "pts", "reb", "ast", "stl", "blk", "tov"):
        proj[c] = rng.uniform(0.5, 10.0, 200)
    proj["fgm"] = proj["fga"] * rng.uniform(0.4, 0.55, 200)
    proj["ftm"] = proj["fta"] * rng.uniform(0.6, 0.9, 200)
    proj["tpm"] = proj["tpa"] * rng.uniform(0.3, 0.4, 200)
    proj["dd_rate"] = rng.uniform(0, 0.5, 200)  # 命中率與雙十率要有個別差異，否則估值球員池不收斂
    monkeypatch.setattr(cli, "read_projection", lambda c, s: proj)
    monkeypatch.setattr(cli.wh, "load_week_counts", lambda c: {2027: 20})
    monkeypatch.setattr(cli.wh, "load_player_weeks", lambda c: pd.DataFrame({"season": [2026]}))
    monkeypatch.setattr(cli.wh, "load_players", lambda c: pd.DataFrame({"player_id": ids, "display_name": ids}))
    monkeypatch.setattr(cli, "REPORTS_DIR", tmp_path)
    result = runner.invoke(cli.app, ["value", "--season", "2027"])
    assert result.exit_code == 0, result.output
    ranks = conn.execute("SELECT per_game_rank FROM projection.player_value WHERE season = 2027 "
                         "AND per_game_total IS NOT NULL ORDER BY per_game_rank").fetchall()
    assert [r[0] for r in ranks] == list(range(1, 201))
    top, band = conn.execute("SELECT sum(dollars) FILTER (WHERE rank <= 156), "
                             "count(*) FILTER (WHERE rank > 156 AND dollars = 1) "
                             "FROM projection.player_value WHERE season = 2027").fetchone()
    assert top == pytest.approx(2400) and band > 0


PROJ = pd.DataFrame([{c: 1.0 for c in PROJECTION_COLUMNS} | {"player_id": "1", "position": "G", "adjusted": False}])


def _project_env(monkeypatch, conn, tmp_path, today):
    use_db(monkeypatch, conn, tmp_path)
    truncate_projection(conn)
    players = pd.DataFrame({"player_id": ["1"], "display_name": ["A"], "current_team_id": ["1"], "position": ["G"],
                            "on_current_roster": [True]})
    proj = PROJ
    prior = pd.DataFrame([{"player_id": "1", "key": "minutes", "value": 30.0, "strength": None}])
    monkeypatch.setattr(cli.wh, "load_games", lambda c: frame([]))
    monkeypatch.setattr(cli.wh, "load_players", lambda c: players)
    monkeypatch.setattr(cli.wh, "load_openers", lambda c: {2027: date(2026, 10, 20)})
    monkeypatch.setattr(cli.wh, "load_bios", lambda c: pd.DataFrame({"player_id": ["1"], "birth_date": [date(2000, 1, 1)]}))
    monkeypatch.setattr(cli, "project_with_prior", lambda *a, **k: (proj, prior))
    monkeypatch.setattr(cli, "today_et", lambda: today)


def test_project_writes_prior_before_opener(monkeypatch, conn, tmp_path):
    _project_env(monkeypatch, conn, tmp_path, date(2026, 10, 10))
    for _ in range(2):
        result = runner.invoke(cli.app, ["project", "--season", "2027"])
        assert result.exit_code == 0, result.output
    assert conn.execute("SELECT count(*) FROM projection.player_prior WHERE season = 2027").fetchone() == (1,)


def test_project_keeps_frozen_prior_after_opener(monkeypatch, conn, tmp_path):
    _project_env(monkeypatch, conn, tmp_path, date(2026, 10, 10))
    runner.invoke(cli.app, ["project", "--season", "2027"])
    monkeypatch.setattr(cli, "today_et", lambda: date(2026, 10, 20))
    monkeypatch.setattr(cli, "project_with_prior", lambda *a, **k: (PROJ, pd.DataFrame(
        [{"player_id": "1", "key": "minutes", "value": 99.0, "strength": None}])))
    result = runner.invoke(cli.app, ["project", "--season", "2027"])
    assert result.exit_code == 0, result.output
    assert "player_prior for season 2027 is frozen since 2026-10-20; kept (use --force-prior to overwrite)" in result.output
    assert conn.execute("SELECT value FROM projection.player_prior WHERE season = 2027").fetchone() == (30.0,)
    forced = runner.invoke(cli.app, ["project", "--season", "2027", "--force-prior"])
    assert forced.exit_code == 0, forced.output
    assert conn.execute("SELECT value FROM projection.player_prior WHERE season = 2027").fetchone() == (99.0,)


def test_project_after_opener_writes_prior_when_none_exists(monkeypatch, conn, tmp_path):
    _project_env(monkeypatch, conn, tmp_path, date(2026, 11, 1))
    result = runner.invoke(cli.app, ["project", "--season", "2027"])
    assert result.exit_code == 0, result.output


def test_backtest_inseason_exit_code_follows_pass(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)
    monkeypatch.setattr(cli, "PARAMS_PATH", tmp_path / "params.json")
    (tmp_path / "params.json").write_text("{}")
    outcome = {"passed": False}
    monkeypatch.setattr(cli, "run_backtest_inseason", lambda *a: ({"lambda": 0.5}, outcome["passed"], tmp_path / "r.md"))
    failed = runner.invoke(cli.app, ["backtest-inseason"])
    assert failed.exit_code == 1 and "params.json 未更新" in failed.output
    outcome["passed"] = True
    ok = runner.invoke(cli.app, ["backtest-inseason"])
    assert ok.exit_code == 0 and "已更新 inseason 區塊" in ok.output


def test_backtest_matchup_exit_code_follows_pass(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)
    monkeypatch.setattr(cli, "PARAMS_PATH", tmp_path / "params.json")
    (tmp_path / "params.json").write_text("{}")
    outcome = {"category": False, "week": True}
    monkeypatch.setattr(cli, "run_backtest_matchup", lambda *a: (
        {"variance_scale": 3.0, "week_spread": 1.0, "category_passed": outcome["category"],
         "week_passed": outcome["week"]},
        outcome["category"] and outcome["week"], tmp_path / "r.md"))
    failed = runner.invoke(cli.app, ["backtest-matchup"])
    assert failed.exit_code == 1 and "對戰勝率校準明顯偏差；params.json 未更新" in failed.output
    outcome.update(category=True, week=False)
    week_failed = runner.invoke(cli.app, ["backtest-matchup"])
    assert week_failed.exit_code == 1
    assert "類別勝率通過，但本週勝率明顯偏差（k = 3.0，a = 1.0）；params.json 未更新" in week_failed.output
    outcome["week"] = True
    ok = runner.invoke(cli.app, ["backtest-matchup"])
    assert ok.exit_code == 0 and "已更新 matchup 區塊（variance_scale = 3.0，week_spread = 1.0）" in ok.output


def test_calibrate_replacement_command(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)
    seen = {}
    table = pd.DataFrame({"bin": ["0.5–0.75"], "n": [10], "mean_abs_dscore": [0.6], "mean_abs_dw": [0.011]})

    def fake_run(c, season, params_path, report_dir, run_date):
        seen.update(season=season, params_path=params_path, report_dir=report_dir)
        return (cli.replacement.Calibration(0.8123, table, False, 10), {"above": 109, "band_last": 193},
                tmp_path / "r.md")

    monkeypatch.setattr(cli.replacement, "run", fake_run)
    result = runner.invoke(cli.app, ["calibrate-replacement", "--season", "2027"])
    assert result.exit_code == 0, result.output
    assert seen == {"season": 2027, "params_path": cli.PARAMS_PATH, "report_dir": cli.BACKTEST_DIR}
    assert "注意：各組平均 |ΔW| 沒有隨 |Δ| 遞增" in result.output
    assert "valuation.replacement_delta = 0.8123（金額 > $1：第 1–109 名；$1：第 110–193 名）" in result.output
    assert "nba-analysis value --season 2027" in result.output


def test_calibrate_replacement_command_fails_cleanly(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)

    def refuse(*a):
        raise ValueError("params.json has no matchup block; run nba-analysis backtest-matchup")

    monkeypatch.setattr(cli.replacement, "run", refuse)
    result = runner.invoke(cli.app, ["calibrate-replacement", "--season", "2027"])
    assert result.exit_code == 1 and "backtest-matchup" in result.output
    assert "Traceback" not in result.output


def test_inseason_command_reports_missing_params_cleanly(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)

    def missing(*a):
        raise FileNotFoundError("params.json 不存在，請先執行 nba-analysis backtest")

    monkeypatch.setattr(cli.inseason, "run", missing)
    result = runner.invoke(cli.app, ["inseason", "--season", "2027", "--as-of", "2026-11-05"])
    assert result.exit_code == 1 and "nba-analysis backtest" in result.output
    assert not isinstance(result.exception, FileNotFoundError)


def test_inseason_command(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)
    seen = {}

    def fake_run(c, season, as_of, params_path, adjustments_path):
        seen.update(season=season, as_of=as_of)
        return RunResult(True, "wrote 3 players", 3)

    monkeypatch.setattr(cli.inseason, "run", fake_run)
    result = runner.invoke(cli.app, ["inseason", "--season", "2027", "--as-of", "2026-11-05"])
    assert result.exit_code == 0 and "wrote 3 players" in result.output
    assert seen == {"season": 2027, "as_of": date(2026, 11, 5)}
    bad = runner.invoke(cli.app, ["inseason", "--season", "2027", "--as-of", "11/05"])
    assert bad.exit_code == 1 and "YYYY-MM-DD" in bad.output


def test_matchup_command_prints_summary(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)
    seen = {}

    def fake_run(c, season, as_of, now, *paths):
        seen.update(season=season, as_of=as_of, now=now, paths=paths)
        return weekly.RunResult(True, "wrote matchup for season 2027 week 3", sample())

    monkeypatch.setattr(cli.weekly, "run", fake_run)
    monkeypatch.setattr(cli, "today_et", lambda: date(2026, 11, 2))
    monkeypatch.setattr(cli.wh, "load_players", lambda c: pd.DataFrame({"player_id": ["a1", "f1"],
                                                                        "display_name": ["Alpha", "Free"]}))
    result = runner.invoke(cli.app, ["matchup", "--season", "2027"])
    assert result.exit_code == 0, result.output
    assert seen["season"] == 2027 and seen["as_of"] == date(2026, 11, 2) and seen["now"].tzinfo is not None
    assert seen["paths"] == (cli.PARAMS_PATH, cli.ROSTERS_PATH, cli.LEAGUE_PATH, cli.WEEKS_PATH, cli.SCHEDULE_PATH,
                             cli.INSEASON_ADJUSTMENTS_PATH)
    assert "A vs B：本週勝率 75%（領先 11 · 拉鋸 0 · 落後 0）" in result.output
    assert "2026-11-03 先發：Util Alpha" in result.output
    assert "1. 簽 Free（剩 3 場）丟 a2：本週勝率 +40.0%，改善 pts，變差 —" in result.output
    assert result.output.rstrip().endswith("wrote matchup for season 2027 week 3")


def test_matchup_command_fails_on_skip(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)
    monkeypatch.setattr(cli.weekly, "run", lambda *a: weekly.RunResult(False, "skipped: weeks.csv has no season 2027"))
    result = runner.invoke(cli.app, ["matchup", "--season", "2027"])
    assert result.exit_code == 1 and "skipped: weeks.csv has no season 2027" in result.output
