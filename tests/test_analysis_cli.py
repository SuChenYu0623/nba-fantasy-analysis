import pytest
from typer.testing import CliRunner

import analysis.cli as cli

runner = CliRunner()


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
