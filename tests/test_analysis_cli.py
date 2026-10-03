from contextlib import nullcontext

import pandas as pd
from typer.testing import CliRunner

import analysis.cli as cli
from analysis.valuation import VALUE_COLUMNS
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
