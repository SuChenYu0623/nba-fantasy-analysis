import psycopg
import pytest
from alembic import command
from alembic.config import Config

from ingest.cli import ALEMBIC_INI
from tests.support import RAW_TABLES, truncate_projection


def test_raw_tables_exist(conn):
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'raw'"
    ).fetchall()
    assert {r[0] for r in rows} == set(RAW_TABLES)


def test_keyed_tables_have_business_key(conn):
    rows = conn.execute(
        """
        SELECT table_name, column_name, data_type FROM information_schema.columns
        WHERE table_schema = 'raw' AND column_name IN ('game_date', 'event_id', 'team_id')
        """
    ).fetchall()
    assert set(rows) == {
        ("espn_scoreboard", "game_date", "date"),
        ("espn_game_summary", "event_id", "text"),
        ("espn_team_roster", "team_id", "text"),
    }


def test_ingest_run_rejects_unknown_status(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO raw.ingest_run (command, status) VALUES ('update', 'weird')")


def test_league_roster_and_teams_perspective_columns(conn):
    roster = conn.execute(
        "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = 'league' AND table_name = 'roster' ORDER BY ordinal_position"
    ).fetchall()
    assert roster == [("team", "text", "NO"), ("player_id", "text", "NO"), ("name", "text", "NO"),
                      ("yahoo_positions", "text", "NO"), ("slot", "text", "NO"), ("is_mine", "boolean", "NO"),
                      ("roster_order", "integer", "NO"), ("updated_at", "timestamp with time zone", "NO")]
    added = conn.execute(
        "SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = 'projection' AND table_name IN ('moves_run', 'player_value', 'inseason_value') "
        "AND column_name IN ('team', 'per_game_total', 'per_game_rank') ORDER BY table_name, column_name"
    ).fetchall()
    assert added == [("inseason_value", "per_game_rank", "integer", "YES"),
                     ("inseason_value", "per_game_total", "double precision", "YES"),
                     ("moves_run", "team", "text", "NO"),
                     ("player_value", "per_game_rank", "integer", "YES"),
                     ("player_value", "per_game_total", "double precision", "YES")]


def test_league_roster_rejects_unknown_slot(conn):
    truncate_projection(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO league.roster (team, player_id, name, yahoo_positions, slot, is_mine, roster_order) "
                     "VALUES ('A', '1', 'x', 'PG', 'Bench', false, 1)")


def test_0006_backfills_moves_team_and_downgrades(conn, settings, test_db):
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", settings.sqlalchemy_url(test_db))
    truncate_projection(conn)
    command.downgrade(cfg, "0005")
    try:
        assert conn.execute("SELECT to_regclass('league.roster')").fetchone() == (None,)
        conn.execute("INSERT INTO projection.moves_run (season, source, my_team, variance_scale, expected_wins, "
                     "category_rates, rosters_dirty) VALUES (2027, 's', 'IU 信徒', 2.0, 6.0, '{}', false)")
    finally:
        command.upgrade(cfg, "head")
    assert conn.execute("SELECT team, my_team FROM projection.moves_run").fetchall() == [("IU 信徒", "IU 信徒")]
