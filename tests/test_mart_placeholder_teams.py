import copy
from datetime import date

import psycopg
import pytest

from ingest.dbt import run_dbt
from ingest.load import insert_keyed
from tests.support import fixture_json, truncate_raw


@pytest.fixture(scope="module")
def wh(settings, test_db):
    event = copy.deepcopy(fixture_json("scoreboard_20260315.json")["events"][0])
    event["id"] = "999000001"
    event["date"] = "2026-11-10T01:00Z"  # 美東 2026-11-09（週一），2027 季
    event["season"]["year"] = 2027
    event["status"]["type"].update(name="STATUS_SCHEDULED", completed=False)
    away = next(c for c in event["competitions"][0]["competitors"] if c["homeAway"] == "away")
    away["team"]["id"] = "-1"
    home_id = next(c for c in event["competitions"][0]["competitors"] if c["homeAway"] == "home")["team"]["id"]

    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        insert_keyed(c, "espn_scoreboard", date(2026, 11, 9), "synthetic://placeholder", {"events": [event]})
        result = run_dbt("build", target="test", capture=True)
        assert result.returncode == 0, result.stdout[-6000:]
        c.home_id = home_id
        yield c


def test_placeholder_team_excluded_from_schedule(wh):
    staged = wh.execute("SELECT count(*) FROM staging.stg_games WHERE away_team_id = '-1'").fetchone()[0]
    assert staged == 1  # staging 保留
    assert wh.execute("SELECT count(*) FROM mart.fct_team_week_schedule WHERE team_id LIKE '-%'").fetchone()[0] == 0
    rows = wh.execute(
        "SELECT games_scheduled FROM mart.fct_team_week_schedule WHERE season = 2027 AND team_id = %s", (wh.home_id,)
    ).fetchall()
    assert rows == [(1,)]


def test_team_game_includes_future_and_excludes_placeholders(wh):
    rows = wh.execute("SELECT season, event_id, game_date_et, team_id FROM mart.fct_team_game WHERE event_id = '999000001'").fetchall()
    assert rows == [(2027, "999000001", date(2026, 11, 9), wh.home_id)]
