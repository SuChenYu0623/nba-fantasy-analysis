import subprocess

import pytest
from typer.testing import CliRunner

import ingest.cli as cli
from ingest import pipeline
from ingest.pipeline import RunStats

runner = CliRunner()


@pytest.fixture
def env(monkeypatch, settings, test_db, conn):
    monkeypatch.setenv("PG_DB", test_db)
    monkeypatch.setattr(cli, "EspnClient", lambda *a, **k: object())
    calls = {"dbt": [], "backup": 0}

    def fake_dbt(*args, **kwargs):
        calls["dbt"].append(args[0])
        if args[0] in calls.get("dbt_raise", {}):
            raise calls["dbt_raise"][args[0]]
        code = calls.get("dbt_fail", {}).get(args[0], 0)
        return subprocess.CompletedProcess(args, code)

    def fake_backup(settings):
        calls["backup"] += 1
        if calls.get("backup_raise"):
            raise calls["backup_raise"]
        if calls.get("backup_fail"):
            raise subprocess.CalledProcessError(1, "pg_dump")

    monkeypatch.setattr(cli, "run_dbt", fake_dbt)
    monkeypatch.setattr(cli, "backup_db", fake_backup)
    return calls


def last_run(conn):
    return conn.execute(
        "SELECT command, args, status, counts, errors FROM raw.ingest_run ORDER BY id DESC LIMIT 1"
    ).fetchone()


def test_update_success(env, conn, monkeypatch):
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats({"espn_news": 1}, []))
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0, result.output
    assert env["dbt"] == ["seed", "run", "test"]
    assert env["backup"] == 1
    assert last_run(conn)[2:4] == ("success", {"espn_news": 1})


def test_update_with_fetch_errors_is_partial(env, conn, monkeypatch):
    err = {"table": "espn_game_summary", "key": "1", "url": "u", "error": "u: HTTP 500"}
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats({}, [err]))
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    assert last_run(conn)[2] == "partial"
    assert last_run(conn)[4] == [err]
    assert "HTTP 500" in result.output
    assert env["dbt"] == ["seed", "run", "test"]


def test_dbt_run_failure_skips_test_and_backup(env, conn, monkeypatch):
    env["dbt_fail"] = {"run": 1}
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    assert env["dbt"] == ["seed", "run"]
    assert env["backup"] == 0
    assert last_run(conn)[2] == "failed"
    assert last_run(conn)[4] == [{"table": "dbt", "key": "run", "url": None, "error": "dbt run exited 1"}]


def test_dbt_test_failure_still_backs_up(env, conn, monkeypatch):
    env["dbt_fail"] = {"test": 1}
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    assert env["backup"] == 1
    assert last_run(conn)[2] == "failed"
    assert last_run(conn)[4] == [{"table": "dbt", "key": "test", "url": None, "error": "dbt test exited 1"}]


def test_backup_failure_marks_failed(env, conn, monkeypatch):
    env["backup_fail"] = True
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    assert last_run(conn)[2] == "failed"
    assert "backup" in last_run(conn)[4][-1]["table"]


def test_backfill_does_not_back_up(env, conn, monkeypatch):
    seen = {}

    def fake_backfill(c, client, season):
        seen["season"] = season
        return RunStats({"espn_scoreboard": 2}, [])

    monkeypatch.setattr(pipeline, "backfill", fake_backfill)
    result = runner.invoke(cli.app, ["backfill", "--season", "2025"])
    assert result.exit_code == 0, result.output
    assert seen == {"season": 2025}
    assert env["backup"] == 0
    assert last_run(conn)[:3] == ("backfill", {"season": 2025}, "success")


def test_unexpected_exception_marks_failed(env, conn, monkeypatch):
    def boom(c, client, today):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(pipeline, "update", boom)
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code != 0
    assert isinstance(result.exception, RuntimeError)
    assert last_run(conn)[2] == "failed"
    err = last_run(conn)[4][-1]
    assert err["table"] == "exception"
    assert "kaboom" in err["error"]


def test_exception_after_status_set_marks_failed(env, conn, monkeypatch):
    env["dbt_raise"] = {"test": FileNotFoundError("dbt")}
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code != 0
    assert isinstance(result.exception, FileNotFoundError)
    assert last_run(conn)[2] == "failed"
    err = last_run(conn)[4][-1]
    assert err["table"] == "exception"
    assert "FileNotFoundError" in err["error"]


def test_keyboard_interrupt_during_backup_marks_failed(env, conn, monkeypatch):
    env["backup_raise"] = KeyboardInterrupt()
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code != 0
    assert last_run(conn)[2] == "failed"
    assert last_run(conn)[4][-1]["table"] == "exception"
