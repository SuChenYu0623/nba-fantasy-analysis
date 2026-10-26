import psycopg
import pytest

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
