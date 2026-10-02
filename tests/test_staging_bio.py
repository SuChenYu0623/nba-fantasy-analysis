import psycopg
import pytest

from ingest.dbt import run_dbt
from ingest.load import insert_keyed
from tests.support import fixture_json, load_fixtures, truncate_raw


# 第二位有生日的名單球員：名單與 espn_athlete 給不同生日，espn_athlete 必須勝出
CONFLICT = [a for a in fixture_json("roster_1.json")["athletes"] if a.get("dateOfBirth")][1]


@pytest.fixture(scope="module")
def wh(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        load_fixtures(c, scoreboards=["scoreboard_20260315.json"], summaries=["summary_401810831.json"], rosters=["roster_1.json"])
        insert_keyed(c, "espn_athlete", "box-only", "u", {"id": "box-only", "dateOfBirth": "1994-11-29T08:00Z"})
        insert_keyed(c, "espn_athlete", CONFLICT["id"], "u", {"id": CONFLICT["id"], "dateOfBirth": "1990-01-02T08:00Z"})
        result = run_dbt("build", target="test", capture=True)
        assert result.returncode == 0, result.stdout[-6000:]
        yield c


def test_bio_from_roster(wh):
    athlete = next(a for a in fixture_json("roster_1.json")["athletes"] if a.get("dateOfBirth"))
    row = wh.execute("SELECT birth_date::text FROM staging.stg_player_bio WHERE player_id = %s", (athlete["id"],)).fetchone()
    assert row == (athlete["dateOfBirth"][:10],)


def test_bio_from_espn_athlete_uses_utc_date(wh):
    row = wh.execute("SELECT birth_date::text FROM staging.stg_player_bio WHERE player_id = 'box-only'").fetchone()
    assert row == ("1994-11-29",)


def test_player_games_carry_position(wh):
    box = fixture_json("summary_401810831.json")["boxscore"]["players"][0]["statistics"][0]["athletes"]
    played = next(a for a in box if a["stats"] and a["stats"][0].isdigit())
    row = wh.execute(
        "SELECT position FROM mart.fct_player_game WHERE event_id = '401810831' AND player_id = %s",
        (played["athlete"]["id"],),
    ).fetchone()
    assert row == (played["athlete"]["position"]["abbreviation"],)


def test_espn_athlete_wins_over_roster(wh):
    assert CONFLICT["dateOfBirth"][:10] != "1990-01-02"
    row = wh.execute("SELECT birth_date::text FROM staging.stg_player_bio WHERE player_id = %s", (CONFLICT["id"],)).fetchone()
    assert row == ("1990-01-02",)
