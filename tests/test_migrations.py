from tests.support import RAW_TABLES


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
    import psycopg
    import pytest

    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO raw.ingest_run (command, status) VALUES ('update', 'weird')")
