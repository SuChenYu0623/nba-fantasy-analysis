import json
from dataclasses import replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

from typer.testing import CliRunner

from ingest.cli import app
from ingest.config import load_settings
from ingest.espn import Fetched
from ingest.yahoo_rosters import CatalogPlayer, RosterSyncError, YahooFetch, sync
from tests.support import git, repo

TEAMS = [f"T{i}" for i in range(12)]


def page(teams=TEAMS):
    return [{"teamId": str(i), "teamName": t, "players": [
        {"slot": "PG", "name": f"Player {i}", "playerId": f"y{i}", "nbaTeam": "X",
         "eligiblePos": ["PG"], "injury": None, "injuryCode": None, "lastGame": None}]} for i, t in enumerate(teams)]


def fetched(teams=None, roster_date=date(2026, 11, 8), matchup=None, matchup_error=None):
    return YahooFetch(page() if teams is None else teams, roster_date, matchup, matchup_error)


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
    res = sync(conn, settings, root, fetch=lambda s: fetched(), catalog=catalog, now=lambda: datetime(2026, 11, 6, 13, 30))
    assert (res.status, res.result, res.players) == ("success", "committed", 12)
    row = conn.execute("SELECT command, status, counts, args FROM raw.ingest_run ORDER BY id DESC LIMIT 1").fetchone()
    assert row[0] == "sync-rosters" and row[1] == "success" and row[2]["players"] == 12 and row[3]["rosters"] == {"result": "committed", "roster_date": "2026-11-08"}
    assert git(root, "log", "-1", "--format=%s").strip() == "chore: update rosters.csv (2026-11-06 13:30)"


def test_sync_unmatched_player_fails_without_writing(conn, settings, tmp_path):
    root = project(tmp_path)
    before = (root / "league" / "rosters.csv").read_text()
    bad = page()
    bad[3]["players"][0]["name"] = "Nobody"
    res = sync(conn, settings, root, fetch=lambda s: fetched(bad), catalog=catalog)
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


def test_sync_records_null_roster_date(conn, settings, tmp_path):
    sync(conn, settings, project(tmp_path), fetch=lambda s: fetched(roster_date=None), catalog=catalog)
    assert conn.execute("SELECT args->'rosters'->'roster_date' FROM raw.ingest_run").fetchone()[0] is None


MATCHUP = {"week": 3, "teams": [
    {"teamName": "T0", "stats": dict.fromkeys(
        ["fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov", "dd"], 1.0)},
    {"teamName": "T1", "stats": dict.fromkeys(
        ["fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov", "dd"], 2.0)},
]}


class QuietEspn:
    def scoreboard(self, day):
        state = "pre" if day == date(2026, 11, 8) else "post"
        return Fetched("http://espn", {"events": [{"status": {"type": {"state": state}}}]})


def cli_env(monkeypatch, conn, settings, tmp_path, fetch):
    """CLI 接上測試資料庫與假的瀏覽器、ESPN；時間固定在台北 2026-11-08 14:30（第 3 週進行中）。"""
    root = project(tmp_path)
    (root / "league" / "weeks.csv").write_text(
        "season,week,start,end,playoff\n2027,1,2026-10-19,2026-10-25,false\n"
        "2027,2,2026-10-26,2026-11-01,false\n2027,3,2026-11-02,2026-11-08,false\n", encoding="utf-8")
    with (root / "league" / "schedule.csv").open("a", encoding="utf-8") as f:
        f.write("2027,3,T0,T1\n")
    monkeypatch.setattr("ingest.cli.load_settings", lambda: replace(settings, pg_db=settings.pg_test_db))
    monkeypatch.setattr("ingest.cli.ROOT", root)
    monkeypatch.setattr("ingest.cli.fetch_rosters", fetch)
    monkeypatch.setattr("ingest.cli.EspnClient", lambda *a, **k: QuietEspn())
    monkeypatch.setattr("ingest.cli.datetime", type("D", (), {
        "now": staticmethod(lambda tz=None: datetime(2026, 11, 8, 14, 30, tzinfo=ZoneInfo("Asia/Taipei")))}))
    monkeypatch.setattr("ingest.cli.sync", lambda conn, s, r, fetch: sync(conn, s, r, fetch, catalog=catalog))
    return root


def test_cli_prints_score_line_and_exit_code_follows_rosters(monkeypatch, conn, settings, tmp_path):
    cli_env(monkeypatch, conn, settings, tmp_path, lambda s, week, my_team: fetched(matchup=MATCHUP))
    result = CliRunner().invoke(app, ["sync-rosters"])
    lines = result.output.splitlines()
    assert result.exit_code == 0 and lines[0] == "committed" and lines[1].startswith("比分：")
    assert conn.execute("SELECT count(*) FROM raw.yahoo_matchup_score").fetchone()[0] == 2


def test_cli_score_failure_does_not_change_exit_code(monkeypatch, conn, settings, tmp_path):
    cli_env(monkeypatch, conn, settings, tmp_path,
            lambda s, week, my_team: fetched(matchup_error="需要人工登入：請執行 nba sync-rosters --login"))
    result = CliRunner().invoke(app, ["sync-rosters"])
    lines = result.output.splitlines()
    assert result.exit_code == 0 and lines[0] == "committed"
    assert lines[1] == "比分：比分抓取失敗：需要人工登入：請執行 nba sync-rosters --login"


def test_roster_failure_does_not_block_score(monkeypatch, conn, settings, tmp_path):
    bad = page()
    bad[3]["players"][0]["name"] = "Nobody"
    cli_env(monkeypatch, conn, settings, tmp_path, lambda s, week, my_team: fetched(bad, matchup=MATCHUP))
    result = CliRunner().invoke(app, ["sync-rosters"])
    assert result.exit_code == 1 and "T3: Nobody" in result.output
    assert result.output.splitlines()[-1].startswith("比分：")
    assert conn.execute("SELECT count(*) FROM raw.yahoo_matchup_score").fetchone()[0] == 2


def test_roster_page_failure_still_records_score_failure(monkeypatch, conn, settings, tmp_path):
    def boom(s, week, my_team):
        raise RosterSyncError("需要人工登入：請執行 nba sync-rosters --login\n步驟：自動登入")

    cli_env(monkeypatch, conn, settings, tmp_path, boom)
    result = CliRunner().invoke(app, ["sync-rosters"])
    assert result.exit_code == 1
    assert result.output.splitlines()[-1] == "比分：比分抓取失敗：需要人工登入：請執行 nba sync-rosters --login"
    run = conn.execute("SELECT status FROM raw.ingest_run WHERE command = 'sync-matchup-score'").fetchone()
    assert run[0] == "failed"


def test_cli_checks_previous_day_before_scrape(monkeypatch, conn, settings, tmp_path):
    """as_of - 1 的狀態在抓取前還是 in，抓完再查才變 post：必須以抓取前為準，判為失敗。"""
    events = []

    class Espn:
        def scoreboard(self, day):
            events.append(("espn", day))
            state = "pre" if day == date(2026, 11, 8) else ("in" if ("fetch",) not in events else "post")
            return Fetched("http://espn", {"events": [{"status": {"type": {"state": state}}}]})

    def fetch(s, week, my_team):
        events.append(("fetch",))
        return fetched(matchup=MATCHUP)

    cli_env(monkeypatch, conn, settings, tmp_path, fetch)
    monkeypatch.setattr("ingest.cli.EspnClient", lambda *a, **k: Espn())
    result = CliRunner().invoke(app, ["sync-rosters"])
    assert events[0] == ("espn", date(2026, 11, 7)) and events[1] == ("fetch",)
    lines = result.output.splitlines()
    assert result.exit_code == 0 and lines[0] == "committed"
    assert lines[1].startswith("比分：比分抓取失敗：Yahoo 對戰比分不可用：2026-11-07 還有比賽沒打完")
    assert conn.execute("SELECT count(*) FROM raw.yahoo_matchup_score").fetchone()[0] == 0


def test_cli_espn_failure_before_scrape_does_not_block_rosters(monkeypatch, conn, settings, tmp_path):
    from ingest.espn import EspnError

    class Espn:
        def scoreboard(self, day):
            raise EspnError("http://espn", "HTTP 500")

    cli_env(monkeypatch, conn, settings, tmp_path, lambda s, week, my_team: fetched(matchup=MATCHUP))
    monkeypatch.setattr("ingest.cli.EspnClient", lambda *a, **k: Espn())
    result = CliRunner().invoke(app, ["sync-rosters"])
    lines = result.output.splitlines()
    assert result.exit_code == 0 and lines[0] == "committed" and lines[1].startswith("比分：比分抓取失敗：ESPN")
