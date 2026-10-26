import copy
import re
from datetime import date

import psycopg
import pytest

from ingest.dbt import run_dbt
from ingest.load import insert_keyed, insert_snapshot
from tests.support import fixture_json, load_fixtures, truncate_raw


def dbt_run_staging():
    result = run_dbt("build", "--select", "staging", target="test", capture=True)
    assert result.returncode == 0, result.stdout[-6000:]


@pytest.fixture
def fresh(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        yield c


def test_players_from_roster(fresh):
    load_fixtures(fresh, rosters=["roster_1.json"])
    dbt_run_staging()
    athlete = fixture_json("roster_1.json")["athletes"][0]
    row = fresh.execute(
        "SELECT display_name, team_id, position, jersey FROM staging.stg_players WHERE player_id = %s",
        (athlete["id"],),
    ).fetchone()
    assert row == (athlete["displayName"], "1", athlete["position"]["abbreviation"], athlete.get("jersey"))
    total = fresh.execute("SELECT count(*) FROM staging.stg_players").fetchone()[0]
    assert total == len(fixture_json("roster_1.json")["athletes"])


def test_traded_player_single_row(fresh):
    roster = fixture_json("roster_1.json")
    traded = roster["athletes"][0]
    insert_keyed(fresh, "espn_team_roster", "1", "u", roster)
    insert_keyed(fresh, "espn_team_roster", "2", "u", {"athletes": [traded]})  # 較晚抓到：已在 2 號隊
    dbt_run_staging()
    rows = fresh.execute("SELECT team_id FROM staging.stg_players WHERE player_id = %s", (traded["id"],)).fetchall()
    assert rows == [("2",)]


def test_injuries_parse_player_id_from_link(fresh):
    load_fixtures(fresh, injuries=["injuries.json"])
    dbt_run_staging()
    payload = fixture_json("injuries.json")
    team = payload["injuries"][0]
    entry = team["injuries"][0]
    player_id = re.search(r"/id/(\d+)", entry["athlete"]["links"][0]["href"]).group(1)
    row = fresh.execute(
        "SELECT team_id, status, short_comment FROM staging.stg_injuries WHERE player_id = %s", (player_id,)
    ).fetchone()
    assert row == (team["id"], entry["status"], entry["shortComment"])
    nulls = fresh.execute("SELECT count(*) FROM staging.stg_injuries WHERE player_id IS NULL").fetchone()[0]
    assert nulls == 0


def test_injuries_one_snapshot_per_day(fresh):
    morning = fixture_json("injuries.json")
    evening = copy.deepcopy(morning)
    evening["injuries"][0]["injuries"][0]["status"] = "Evening-Status"
    insert_snapshot(fresh, "espn_injuries", "u", morning)
    insert_snapshot(fresh, "espn_injuries", "u", evening)
    fresh.execute("UPDATE raw.espn_injuries SET fetched_at = '2026-10-02 12:00-04' WHERE id = 1")
    fresh.execute("UPDATE raw.espn_injuries SET fetched_at = '2026-10-02 20:00-04' WHERE id = 2")
    dbt_run_staging()

    dates = fresh.execute("SELECT DISTINCT snapshot_date FROM staging.stg_injuries").fetchall()
    assert dates == [(date(2026, 10, 2),)]
    statuses = fresh.execute("SELECT status FROM staging.stg_injuries").fetchall()
    assert ("Evening-Status",) in statuses


def test_injuries_return_date_and_fantasy_status(fresh):
    payload = fixture_json("injuries.json")
    entry = payload["injuries"][0]["injuries"][0]
    player_id = re.search(r"/id/(\d+)", entry["athlete"]["links"][0]["href"]).group(1)
    load_fixtures(fresh, injuries=["injuries.json"])
    dbt_run_staging()
    row = fresh.execute(
        "SELECT return_date, fantasy_status FROM staging.stg_injuries WHERE player_id = %s", (player_id,)
    ).fetchone()
    assert row == (date(2027, 7, 1), "OFS")

    # 沒有 details 的 entry：兩欄皆為 NULL，不影響 build
    truncate_raw(fresh)
    del entry["details"]
    insert_snapshot(fresh, "espn_injuries", "u", payload)
    dbt_run_staging()
    row = fresh.execute(
        "SELECT return_date, fantasy_status FROM staging.stg_injuries WHERE player_id = %s", (player_id,)
    ).fetchone()
    assert row == (None, None)


def test_news_dedup_and_athletes(fresh):
    news = fixture_json("news.json")
    insert_snapshot(fresh, "espn_news", "u", news)
    insert_snapshot(fresh, "espn_news", "u", news)  # 隔天抓到同一批文章
    dbt_run_staging()

    articles = fresh.execute("SELECT count(*) FROM staging.stg_news").fetchone()[0]
    assert articles == len({a["id"] for a in news["articles"] if a.get("id") is not None})

    expected = {
        (str(a["id"]), str(c["athleteId"]))
        for a in news["articles"]
        for c in a.get("categories", [])
        if c.get("type") == "athlete" and c.get("athleteId") is not None
    }
    rows = set(fresh.execute("SELECT article_id, player_id FROM staging.stg_news_athletes").fetchall())
    assert rows == expected


def test_injuries_malformed_return_date_becomes_null(fresh):
    payload = fixture_json("injuries.json")
    entries = payload["injuries"][0]["injuries"]
    ids = []
    for entry, bad in zip(entries[:2], ["TBD", ""]):
        entry["details"]["returnDate"] = bad
        ids.append(re.search(r"/id/(\d+)", entry["athlete"]["links"][0]["href"]).group(1))
    insert_snapshot(fresh, "espn_injuries", "u", payload)
    dbt_run_staging()
    rows = fresh.execute(
        "SELECT return_date FROM staging.stg_injuries WHERE player_id = ANY(%s)", (ids,)
    ).fetchall()
    assert len(rows) == 2 and all(r == (None,) for r in rows)
