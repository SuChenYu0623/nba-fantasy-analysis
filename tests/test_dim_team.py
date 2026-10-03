import psycopg
import pytest

from ingest.dbt import run_dbt
from ingest.load import insert_keyed
from tests.support import fixture_json, load_fixtures, truncate_raw


@pytest.fixture(scope="module")
def wh(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        load_fixtures(c, rosters=["roster_1.json"])
        renamed = fixture_json("roster_1.json")
        renamed["team"] = {**renamed["team"], "abbreviation": "ATX", "displayName": "Atlanta Renamed"}
        insert_keyed(c, "espn_team_roster", "1", "fixture://renamed", renamed)  # 較新的一筆
        result = run_dbt("build", target="test", capture=True)
        assert result.returncode == 0, result.stdout[-6000:]
        yield c


def test_dim_team_uses_latest_roster(wh):
    rows = wh.execute("SELECT team_id, abbreviation, display_name FROM mart.dim_team").fetchall()
    assert rows == [("1", "ATX", "Atlanta Renamed")]
