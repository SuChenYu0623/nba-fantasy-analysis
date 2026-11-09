import json
import os
import subprocess
from datetime import date, datetime
from pathlib import Path

from ingest.espn import EspnError, Fetched
from ingest.load import insert_keyed, insert_snapshot


RAW_TABLES = (
    "espn_scoreboard",
    "espn_game_summary",
    "espn_team_roster",
    "espn_injuries",
    "espn_news",
    "espn_athlete",
    "yahoo_matchup_score",
    "ingest_run",
)


def truncate_raw(conn) -> None:
    conn.execute("TRUNCATE " + ", ".join(f"raw.{t}" for t in RAW_TABLES) + " RESTART IDENTITY")

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def synthetic_summary(completed: bool = True) -> dict:
    return {
        "boxscore": {"players": []},
        "header": {"competitions": [{"status": {"type": {"completed": completed}}}]},
        "gameInfo": {},
    }


class FakeClient:
    """以 dict 提供回傳內容的 ESPN client 替身；呼叫順序記錄在 calls。"""

    def __init__(self, scoreboards=None, summaries=None, fail_summaries=(), fail_teams=False):
        self.scoreboards = scoreboards or {}
        self.summaries = summaries or {}
        self.fail_summaries = set(fail_summaries)
        self.fail_teams = fail_teams
        self.calls = []

    def scoreboard(self, day: date) -> Fetched:
        self.calls.append(("scoreboard", day))
        return Fetched(f"fake://scoreboard/{day}", self.scoreboards.get(day, {"events": []}))

    def summary(self, event_id: str) -> Fetched:
        self.calls.append(("summary", event_id))
        if event_id in self.fail_summaries:
            raise EspnError(f"fake://summary/{event_id}", "HTTP 500")
        return Fetched(f"fake://summary/{event_id}", self.summaries.get(event_id, synthetic_summary()))

    def teams(self) -> list[str]:
        self.calls.append(("teams",))
        if self.fail_teams:
            raise EspnError("fake://teams", "HTTP 500")
        return ["1"]

    def roster(self, team_id: str) -> Fetched:
        self.calls.append(("roster", team_id))
        return Fetched(f"fake://roster/{team_id}", {"athletes": []})

    def injuries(self) -> Fetched:
        self.calls.append(("injuries",))
        return Fetched("fake://injuries", {"injuries": []})

    def news(self) -> Fetched:
        self.calls.append(("news",))
        return Fetched("fake://news", {"articles": []})

    def athlete(self, athlete_id: str) -> Fetched:
        self.calls.append(("athlete", athlete_id))
        return Fetched(f"fake://athlete/{athlete_id}", {"id": athlete_id, "dateOfBirth": "1990-01-01T08:00Z"})


def load_fixtures(conn, scoreboards=(), summaries=(), rosters=(), injuries=(), news=()) -> None:
    for name in scoreboards:
        day = datetime.strptime(name.removeprefix("scoreboard_").removesuffix(".json"), "%Y%m%d").date()
        insert_keyed(conn, "espn_scoreboard", day, f"fixture://{name}", fixture_json(name))
    for name in summaries:
        event_id = name.removeprefix("summary_").removesuffix(".json")
        insert_keyed(conn, "espn_game_summary", event_id, f"fixture://{name}", fixture_json(name))
    for name in rosters:
        team_id = name.removeprefix("roster_").removesuffix(".json")
        insert_keyed(conn, "espn_team_roster", team_id, f"fixture://{name}", fixture_json(name))
    for name in injuries:
        insert_snapshot(conn, "espn_injuries", f"fixture://{name}", fixture_json(name))
    for name in news:
        insert_snapshot(conn, "espn_news", f"fixture://{name}", fixture_json(name))


def truncate_projection(conn) -> None:
    conn.execute(
        "TRUNCATE projection.player_projection, projection.player_value, projection.player_prior, "
        "projection.inseason_projection, projection.inseason_value, "
        "projection.moves_run, projection.moves_waiver, projection.moves_trade, projection.moves_missing, "
        "projection.matchup_run, projection.matchup_team, projection.matchup_category, projection.matchup_lineup, "
        "projection.matchup_stream, projection.matchup_out, league.roster"
    )


def git(root, *args):
    # 清掉 GIT_* 環境變數，避免在 git hook 內跑 pytest 時誤操作到真正的專案 repo
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True, env=env).stdout


def repo(tmp_path, content="team,player_id,name,yahoo_positions,slot\nT,1,A,PG,BN\n"):
    """在 tmp_path 建一個只有 league/rosters.csv 與 other.txt 的 git repo（一個 init commit）。"""
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "t@example.test")
    git(tmp_path, "config", "user.name", "t")
    (tmp_path / "league").mkdir()
    (tmp_path / "league" / "rosters.csv").write_text(content, encoding="utf-8")
    (tmp_path / "other.txt").write_text("x")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path
