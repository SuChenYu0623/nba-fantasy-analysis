import subprocess
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

import ingest.cli as cli
from analysis.inseason import RunResult
from analysis.league import LeagueError
from analysis.moves import RunResult as MovesResult
from analysis.weekly import RunResult as MatchupResult
from ingest import pipeline
from ingest.pipeline import RunStats
from ingest.yahoo_rosters import SyncResult
from tests.support import truncate_projection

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
    calls["inseason"] = []

    def fake_inseason(conn, season, as_of, params_path, adjustments_path):
        calls["inseason"].append((season, as_of))
        if calls.get("inseason_raise"):
            raise calls["inseason_raise"]
        return calls.get("inseason_result", RunResult(False, "skipped: test", 0))

    monkeypatch.setattr(cli.analysis_inseason, "run", fake_inseason)
    calls["moves"] = []

    def fake_moves(conn, season, params_path, rosters_path, league_path):
        calls["moves"].append((season, len(calls["inseason"])))
        if calls.get("moves_raise"):
            raise calls["moves_raise"]
        return calls.get("moves_result", MovesResult(False, "skipped: test"))

    monkeypatch.setattr(cli.analysis_moves, "run", fake_moves)
    calls["matchup"] = []

    def fake_matchup(conn, season, as_of, *paths):
        calls["matchup"].append((season, as_of, len(calls["moves"])))
        if calls.get("matchup_raise"):
            raise calls["matchup_raise"]
        return calls.get("matchup_result", MatchupResult(False, "skipped: test"))

    monkeypatch.setattr(cli.analysis_weekly, "run", fake_matchup)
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


def test_update_writes_inseason_snapshot(env, conn, monkeypatch):
    env["inseason_result"] = RunResult(True, "wrote 3 players for season 2027 as of 2026-11-05", 3)
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats({"espn_news": 1}, []))
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0, result.output
    assert last_run(conn)[2:4] == ("success", {"espn_news": 1, "inseason_projection": 3})
    assert "wrote 3 players" in result.output
    assert len(env["inseason"]) == 1
    assert last_run(conn)[1]["inseason"] == "wrote 3 players for season 2027 as of 2026-11-05"


def test_update_skipped_inseason_is_success(env, conn, monkeypatch):
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0
    assert "inseason: skipped: test" in result.output
    assert last_run(conn)[2] == "success"
    assert last_run(conn)[1]["inseason"] == "skipped: test"


def test_update_inseason_failure_is_partial_and_still_backs_up(env, conn, monkeypatch):
    env["inseason_raise"] = RuntimeError("boom")
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    status, errors = last_run(conn)[2], last_run(conn)[4]
    assert status == "partial"
    assert errors[0]["table"] == "inseason" and "boom" in errors[0]["error"]
    assert env["backup"] == 1


def test_update_skips_inseason_when_dbt_test_fails(env, conn, monkeypatch):
    env["dbt_fail"] = {"test": 1}
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    runner.invoke(cli.app, ["update"])
    assert env["inseason"] == []
    assert env["moves"] == []
    assert env["matchup"] == []


def test_backfill_does_not_run_inseason(env, conn, monkeypatch):
    monkeypatch.setattr(pipeline, "backfill", lambda c, client, season: RunStats())
    runner.invoke(cli.app, ["backfill", "--season", "2026"])
    assert env["inseason"] == []
    assert env["moves"] == []
    assert env["matchup"] == []


def test_update_writes_moves_after_inseason(env, conn, monkeypatch):
    env["moves_result"] = MovesResult(True, "wrote moves for 12 teams for season 2027 from A 季前預測（2027 季）: IU 信徒 E = 6.10",
                                      None, 12)
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats({"espn_news": 1}, []))
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0, result.output
    assert len(env["moves"]) == 1 and env["moves"][0][1] == 1  # 季中快照已先執行
    assert last_run(conn)[2:4] == ("success", {"espn_news": 1, "moves_run": 12})
    assert last_run(conn)[1]["moves"].startswith("wrote moves for 12 teams")
    assert "moves: wrote moves for 12 teams" in result.output
    assert env["backup"] == 1


def test_update_skipped_moves_is_success(env, conn, monkeypatch):
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0
    assert "moves: skipped: test" in result.output
    assert last_run(conn)[2] == "success"
    assert last_run(conn)[1]["moves"] == "skipped: test"
    assert "moves_run" not in last_run(conn)[3]


def test_update_moves_failure_is_partial_and_still_backs_up(env, conn, monkeypatch):
    env["moves_raise"] = LeagueError("expected 12 teams, got 11")
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    args, status, counts, errors = last_run(conn)[1:5]
    assert status == "partial" and "moves_run" not in counts and "moves" not in args
    assert errors[0]["table"] == "moves" and "12 teams" in errors[0]["error"]
    assert args["inseason"] == "skipped: test"
    assert env["backup"] == 1


def test_update_runs_moves_after_inseason_failure(env, conn, monkeypatch):
    env["inseason_raise"] = RuntimeError("boom")
    env["moves_result"] = MovesResult(True, "wrote moves for 12 teams for season 2027 from A 季前預測（2027 季）: IU 信徒 E = 6.10", None, 12)
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    args, status, counts, errors = last_run(conn)[1:5]
    assert status == "partial" and [e["table"] for e in errors] == ["inseason"]
    assert counts == {"moves_run": 12} and args["moves"].startswith("wrote moves for 12 teams")
    assert env["backup"] == 1


def test_update_moves_failure_keeps_inseason_snapshot(env, conn, monkeypatch):
    truncate_projection(conn)

    def writing_inseason(c, season, as_of, params_path, adjustments_path):
        env["inseason"].append((season, as_of))
        c.execute("INSERT INTO projection.player_prior (season, player_id, key, value, params_hash) "
                  "VALUES (2027, 'x', 'minutes', 1, 'h')")
        return RunResult(True, "wrote 1 players", 1)

    monkeypatch.setattr(cli.analysis_inseason, "run", writing_inseason)
    env["moves_raise"] = RuntimeError("moves boom")
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    runner.invoke(cli.app, ["update"])
    assert conn.execute("SELECT count(*) FROM projection.player_prior").fetchone() == (1,)
    assert last_run(conn)[2] == "partial"


MATCHUP_MESSAGE = ("wrote matchup for season 2027 week 3 (2026-11-02 – 2026-11-08) from A 季前預測（2027 季）: "
                   "IU 信徒 vs Evan W = 57%")


def test_update_writes_matchup_after_moves(env, conn, monkeypatch):
    env["matchup_result"] = MatchupResult(True, MATCHUP_MESSAGE)
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats({"espn_news": 1}, []))
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0, result.output
    assert len(env["matchup"]) == 1 and env["matchup"][0][2] == 1  # 交易建議已先執行
    assert env["matchup"][0][0] == cli.analysis_inseason.season_of(env["matchup"][0][1])
    assert last_run(conn)[2:4] == ("success", {"espn_news": 1, "matchup_run": 1})
    assert last_run(conn)[1]["matchup"] == MATCHUP_MESSAGE
    assert f"matchup: {MATCHUP_MESSAGE}" in result.output
    assert env["backup"] == 1


def test_update_skipped_matchup_is_success(env, conn, monkeypatch):
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0
    assert "matchup: skipped: test" in result.output
    assert last_run(conn)[1]["matchup"] == "skipped: test" and "matchup_run" not in last_run(conn)[3]


def test_update_matchup_failure_is_partial_and_still_backs_up(env, conn, monkeypatch):
    env["matchup_raise"] = ValueError("weeks.csv: missing columns ['playoff']")
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    args, status, counts, errors = last_run(conn)[1:5]
    assert status == "partial" and "matchup_run" not in counts and "matchup" not in args
    assert errors[0]["table"] == "matchup" and "playoff" in errors[0]["error"]
    assert args["moves"] == "skipped: test"
    assert env["backup"] == 1


def test_update_runs_matchup_after_moves_failure(env, conn, monkeypatch):
    env["moves_raise"] = RuntimeError("moves boom")
    env["matchup_result"] = MatchupResult(True, MATCHUP_MESSAGE)
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    args, status, counts, errors = last_run(conn)[1:5]
    assert status == "partial" and [e["table"] for e in errors] == ["moves"]
    assert counts == {"matchup_run": 1} and args["matchup"] == MATCHUP_MESSAGE


def test_sync_rosters_score_exception_does_not_change_exit_code(env, monkeypatch):
    monkeypatch.setenv("YAHOO_ROSTERS_URL", "https://example.test/rosters")
    monkeypatch.setattr(cli, "score_plan", lambda now, root: None)
    monkeypatch.setattr(cli, "fetch_rosters", lambda *a, **k: SimpleNamespace(matchup=None, matchup_error=None))

    def fake_sync(conn, settings, root, fetch):
        fetch(settings)
        return SyncResult("success", "committed", 12, [])

    monkeypatch.setattr(cli, "sync", fake_sync)

    def boom(*a, **k):
        raise RuntimeError("連線中斷\n第二行")

    monkeypatch.setattr(cli, "sync_score", boom)
    result = runner.invoke(cli.app, ["sync-rosters"])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0] == "committed"
    assert lines[1] == "比分：比分抓取失敗：RuntimeError('連線中斷\\n第二行')"
