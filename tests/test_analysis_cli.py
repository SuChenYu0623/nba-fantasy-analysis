from contextlib import nullcontext
from datetime import date

import pandas as pd
from typer.testing import CliRunner

import analysis.cli as cli
from analysis.inseason import RunResult
from analysis.projection import PROJECTION_COLUMNS
from analysis.valuation import VALUE_COLUMNS
from tests.analysis_support import frame
from tests.support import truncate_projection

runner = CliRunner()

PARAMS = ('{"projection": {"decay": 0.5, "shrink_target": "position", "minutes_basis": "season", '
          '"age_adjust": true, "games_k": 41.0}, "valuation": {"method": "z"}}')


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


def _project_env(monkeypatch, conn, tmp_path, today):
    use_db(monkeypatch, conn, tmp_path)
    truncate_projection(conn)
    players = pd.DataFrame({"player_id": ["1"], "display_name": ["A"], "current_team_id": ["1"], "position": ["G"],
                            "on_current_roster": [True]})
    proj = pd.DataFrame([{c: 1.0 for c in PROJECTION_COLUMNS} | {"player_id": "1", "position": "G", "adjusted": False}])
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


def test_project_refuses_to_overwrite_prior_after_opener(monkeypatch, conn, tmp_path):
    _project_env(monkeypatch, conn, tmp_path, date(2026, 10, 10))
    runner.invoke(cli.app, ["project", "--season", "2027"])
    monkeypatch.setattr(cli, "today_et", lambda: date(2026, 10, 20))
    result = runner.invoke(cli.app, ["project", "--season", "2027"])
    assert result.exit_code == 1
    assert "frozen" in result.output and "--force-prior" in result.output
    forced = runner.invoke(cli.app, ["project", "--season", "2027", "--force-prior"])
    assert forced.exit_code == 0, forced.output


def test_project_after_opener_writes_prior_when_none_exists(monkeypatch, conn, tmp_path):
    _project_env(monkeypatch, conn, tmp_path, date(2026, 11, 1))
    result = runner.invoke(cli.app, ["project", "--season", "2027"])
    assert result.exit_code == 0, result.output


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
