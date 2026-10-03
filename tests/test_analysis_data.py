from datetime import date

import psycopg
import pytest

from analysis import data
from ingest.dbt import run_dbt
from tests.support import load_fixtures, truncate_raw


@pytest.fixture(scope="module")
def wh(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        load_fixtures(c, scoreboards=["scoreboard_20260315.json"], summaries=["summary_401810831.json"], rosters=["roster_1.json"])
        result = run_dbt("build", target="test", capture=True)
        assert result.returncode == 0, result.stdout[-6000:]
        yield c


def test_load_games_shape(wh):
    games = data.load_games(wh)
    assert list(games.columns) == data.GAME_COLUMNS
    assert len(games) > 0
    assert set(games["event_id"]) == {"401810831"}
    assert games["dd"].isin([0, 1]).all()
    assert games["position"].notna().all()


def test_load_openers_and_week_counts(wh):
    assert data.load_openers(wh) == {2026: date(2026, 3, 15)}
    counts = data.load_week_counts(wh)
    assert counts[2023] == 25 and counts[2027] == 25


def test_load_players_and_bios(wh):
    players = data.load_players(wh)
    assert {"player_id", "display_name", "current_team_id", "position", "on_current_roster"} <= set(players.columns)
    bios = data.load_bios(wh)
    assert list(bios.columns) == ["player_id", "birth_date"]
    assert all(isinstance(b, date) for b in bios["birth_date"])


def test_projection_tables_exist(wh):
    rows = wh.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'projection'"
    ).fetchall()
    assert {r[0] for r in rows} == {"player_projection", "player_value", "player_prior", "inseason_projection", "inseason_value"}
