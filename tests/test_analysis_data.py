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
    assert {r[0] for r in rows} == {"player_projection", "player_value", "player_prior", "inseason_projection", "inseason_value",
                                    "moves_run", "moves_waiver", "moves_trade", "moves_missing",
                                    "matchup_run", "matchup_team", "matchup_category", "matchup_lineup", "matchup_stream",
                                    "matchup_out"}


def test_load_schedule_and_fantasy_weeks(wh):
    schedule = data.load_schedule(wh)
    assert list(schedule.columns) == ["season", "game_date", "team_id"]
    assert len(schedule) == 14  # fixture：7 場例行賽 × 2 隊
    assert set(schedule["game_date"]) == {date(2026, 3, 15)}
    weeks = data.load_fantasy_weeks(wh)
    assert list(weeks.columns) == ["season", "week_num", "start_date", "end_date"]
    week = weeks[(weeks["season"] == 2026) & (weeks["start_date"] == date(2026, 3, 9))]
    assert week["end_date"].tolist() == [date(2026, 3, 15)]


def test_load_played_counts_only_minutes_before_date(wh):
    with wh.transaction():
        wh.execute(
            "INSERT INTO mart.fct_player_game (event_id, player_id, season, game_date_et, minutes) VALUES "
            "('x1', 'early', 2027, '2026-11-01', 25), ('x1', 'dnp', 2027, '2026-11-01', 0), "
            "('x2', 'today', 2027, '2026-11-05', 30)"
        )
        # dnp 只有上場 0 分鐘、today 的比賽在 before 當天、fixture 原有的球員是 2026 季
        assert data.load_played(wh, 2027, date(2026, 11, 5)) == {"early"}
        assert data.load_played(wh, 2027, date(2026, 11, 6)) == {"early", "today"}
        raise psycopg.Rollback()
