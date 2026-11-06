import json
from dataclasses import replace
from datetime import datetime

from typer.testing import CliRunner

from ingest.cli import app
from ingest.config import load_settings
from ingest.yahoo_rosters import CatalogPlayer, RosterSyncError, sync
from tests.support import git, repo

TEAMS = [f"T{i}" for i in range(12)]


def page(teams=TEAMS):
    return [{"teamId": str(i), "teamName": t, "players": [
        {"slot": "PG", "name": f"Player {i}", "playerId": f"y{i}", "nbaTeam": "X",
         "eligiblePos": ["PG"], "injury": None, "injuryCode": None, "lastGame": None}]} for i, t in enumerate(teams)]


def catalog(_conn):
    return [CatalogPlayer(str(i), f"Player {i}", True) for i in range(12)]


def project(tmp_path):
    root = repo(tmp_path)
    (root / "league" / "league.json").write_text(json.dumps({"my_team": "T0"}))
    (root / "league" / "schedule.csv").write_text("season,week,team_a,team_b\n" + "".join(
        f"2027,1,{a},{b}\n" for a, b in zip(TEAMS[::2], TEAMS[1::2])))
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "league")
    return root


def test_sync_success_commits_and_records_run(conn, settings, tmp_path):
    root = project(tmp_path)
    res = sync(conn, settings, root, fetch=lambda s: page(), catalog=catalog, now=lambda: datetime(2026, 11, 6, 13, 30))
    assert (res.status, res.result, res.players) == ("success", "committed", 12)
    row = conn.execute("SELECT command, status, counts, args FROM raw.ingest_run ORDER BY id DESC LIMIT 1").fetchone()
    assert row[0] == "sync-rosters" and row[1] == "success" and row[2]["players"] == 12 and row[3]["rosters"]["result"] == "committed"
    assert git(root, "log", "-1", "--format=%s").strip() == "chore: update rosters.csv (2026-11-06 13:30)"


def test_sync_unmatched_player_fails_without_writing(conn, settings, tmp_path):
    root = project(tmp_path)
    before = (root / "league" / "rosters.csv").read_text()
    bad = page()
    bad[3]["players"][0]["name"] = "Nobody"
    res = sync(conn, settings, root, fetch=lambda s: bad, catalog=catalog)
    assert res.status == "failed" and "T3: Nobody (yahoo y3)" in res.errors[0]
    assert (root / "league" / "rosters.csv").read_text() == before
    row = conn.execute("SELECT status, errors FROM raw.ingest_run ORDER BY id DESC LIMIT 1").fetchone()
    assert row[0] == "failed" and row[1][0]["table"] == "rosters"


def test_sync_fetch_error_is_recorded(conn, settings, tmp_path):
    def boom(s):
        raise RosterSyncError("需要人工登入")

    res = sync(conn, settings, project(tmp_path), fetch=boom, catalog=catalog)
    assert res.status == "failed" and res.errors == ["需要人工登入"]


def test_cli_requires_rosters_url(monkeypatch):
    monkeypatch.setattr("ingest.cli.load_settings", lambda: replace(load_settings(), yahoo_rosters_url=""))
    result = CliRunner().invoke(app, ["sync-rosters"])
    assert result.exit_code == 1 and "YAHOO_ROSTERS_URL" in result.output


def test_cli_login_error_exits_1_with_message(monkeypatch):
    def boom(s):
        raise RosterSyncError("登入視窗逾時：5 分鐘內沒有完成登入\nURL：x")

    monkeypatch.setattr("ingest.cli.interactive_login", boom)
    result = CliRunner().invoke(app, ["sync-rosters", "--login"])
    assert result.exit_code == 1 and result.output.startswith("登入視窗逾時")
