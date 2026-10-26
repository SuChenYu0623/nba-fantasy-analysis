from datetime import date

import psycopg
import pytest

from analysis.data import load_injuries
from ingest.dbt import run_dbt
from ingest.load import insert_snapshot
from tests.support import fixture_json, truncate_raw


@pytest.fixture
def wh(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        yield c


def test_player_injury_keeps_every_snapshot(wh):
    payload = fixture_json("injuries.json")
    insert_snapshot(wh, "espn_injuries", "u", payload)
    insert_snapshot(wh, "espn_injuries", "u", payload)
    wh.execute("UPDATE raw.espn_injuries SET fetched_at = '2026-10-02 12:00-04' WHERE id = 1")
    wh.execute("UPDATE raw.espn_injuries SET fetched_at = '2026-10-03 12:00-04' WHERE id = 2")
    result = run_dbt("build", "--select", "+fct_player_injury", target="test", capture=True)
    assert result.returncode == 0, result.stdout[-6000:]

    days = wh.execute("SELECT count(DISTINCT snapshot_date) FROM mart.fct_player_injury").fetchone()[0]
    assert days == 2
    cols = wh.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'mart' AND table_name = 'fct_player_injury' ORDER BY ordinal_position"
    ).fetchall()
    assert [c[0] for c in cols] == ["snapshot_date", "player_id", "fantasy_status", "return_date", "short_comment"]


@pytest.fixture
def two_snapshots(wh):
    payload = fixture_json("injuries.json")
    insert_snapshot(wh, "espn_injuries", "u", payload)
    insert_snapshot(wh, "espn_injuries", "u", payload)
    wh.execute("UPDATE raw.espn_injuries SET fetched_at = '2026-10-24 12:00-04' WHERE id = 1")
    wh.execute("UPDATE raw.espn_injuries SET fetched_at = '2026-10-26 12:00-04' WHERE id = 2")
    result = run_dbt("build", "--select", "+fct_player_injury", target="test", capture=True)
    assert result.returncode == 0, result.stdout[-6000:]
    return wh


def test_load_injuries_uses_latest_snapshot_not_after_as_of(two_snapshots):
    expected = two_snapshots.execute(
        "SELECT count(*) FROM mart.fct_player_injury WHERE snapshot_date = '2026-10-24'"
    ).fetchone()[0]
    got = load_injuries(two_snapshots, date(2026, 10, 25))
    assert expected > 0 and len(got) == expected
    assert list(got.columns) == ["player_id", "fantasy_status", "return_date"]
    assert len(load_injuries(two_snapshots, date(2026, 10, 26))) == expected


def test_load_injuries_before_first_snapshot_is_empty(two_snapshots):
    got = load_injuries(two_snapshots, date(2026, 10, 23))
    assert got.empty and list(got.columns) == ["player_id", "fantasy_status", "return_date"]
