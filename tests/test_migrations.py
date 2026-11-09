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


def test_matchup_tables(conn):
    cols = conn.execute(
        "SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = 'projection' AND table_name LIKE 'matchup%' ORDER BY table_name, ordinal_position"
    ).fetchall()
    assert cols == [
        ("matchup_category", "run_id", "bigint", "NO"), ("matchup_category", "team", "text", "NO"),
        ("matchup_category", "category", "text", "NO"), ("matchup_category", "actual", "double precision", "YES"),
        ("matchup_category", "projected", "double precision", "YES"),
        ("matchup_category", "win_prob", "double precision", "YES"),
        ("matchup_lineup", "run_id", "bigint", "NO"), ("matchup_lineup", "team", "text", "NO"),
        ("matchup_lineup", "game_date", "date", "NO"), ("matchup_lineup", "player_id", "text", "NO"),
        ("matchup_lineup", "slot", "text", "NO"), ("matchup_lineup", "recommended", "boolean", "NO"),
        ("matchup_lineup", "bench_gain", "double precision", "YES"),
        ("matchup_out", "run_id", "bigint", "NO"), ("matchup_out", "player_id", "text", "NO"),
        ("matchup_out", "return_date", "date", "NO"),
        ("matchup_run", "id", "bigint", "NO"), ("matchup_run", "season", "integer", "NO"),
        ("matchup_run", "week", "integer", "NO"), ("matchup_run", "week_start", "date", "NO"),
        ("matchup_run", "week_end", "date", "NO"), ("matchup_run", "run_at", "timestamp with time zone", "NO"),
        ("matchup_run", "as_of", "date", "NO"), ("matchup_run", "source", "text", "NO"),
        ("matchup_run", "my_team", "text", "NO"), ("matchup_run", "variance_scale", "double precision", "NO"),
        ("matchup_run", "rosters_dirty", "boolean", "NO"), ("matchup_run", "week_spread", "double precision", "YES"),
        ("matchup_run", "method", "text", "YES"), ("matchup_run", "projection_as_of", "date", "YES"),
        ("matchup_run", "open_from", "date", "YES"),
        ("matchup_stream", "run_id", "bigint", "NO"), ("matchup_stream", "team", "text", "NO"),
        ("matchup_stream", "rank", "integer", "NO"), ("matchup_stream", "add_id", "text", "NO"),
        ("matchup_stream", "drop_id", "text", "NO"), ("matchup_stream", "add_games", "integer", "NO"),
        ("matchup_stream", "delta", "double precision", "NO"), ("matchup_stream", "gain_cat", "text", "YES"),
        ("matchup_stream", "loss_cat", "text", "YES"),
        ("matchup_team", "run_id", "bigint", "NO"), ("matchup_team", "team", "text", "NO"),
        ("matchup_team", "opponent", "text", "YES"), ("matchup_team", "expected_wins", "double precision", "YES"),
        ("matchup_team", "games_played", "integer", "NO"), ("matchup_team", "games_remaining", "integer", "NO"),
        ("matchup_team", "win_prob_week", "double precision", "YES"),
        ("matchup_team", "score_run_id", "bigint", "YES"), ("matchup_team", "unavailable_reason", "text", "YES"),
    ]



def test_0008_adds_nullable_win_prob_week_and_downgrades(conn, settings, test_db):
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", settings.sqlalchemy_url(test_db))
    truncate_projection(conn)
    command.downgrade(cfg, "0007")
    try:
        assert conn.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema = 'projection' "
                            "AND table_name = 'matchup_team' AND column_name = 'win_prob_week'").fetchone() == (0,)
        run_id = conn.execute(
            "INSERT INTO projection.matchup_run (season, week, week_start, week_end, as_of, source, my_team, "
            "variance_scale, rosters_dirty) VALUES (2027, 1, '2026-10-19', '2026-10-25', '2026-10-18', 's', 'A', 2.5, "
            "false) RETURNING id").fetchone()[0]
        conn.execute("INSERT INTO projection.matchup_team (run_id, team, opponent, expected_wins, games_played, "
                     "games_remaining) VALUES (%s, 'A', 'B', 5.8, 0, 30)", (run_id,))
    finally:
        command.upgrade(cfg, "head")
    # 0008 之前的執行沒有本週勝率：保留為 NULL
    assert conn.execute("SELECT opponent, expected_wins, win_prob_week FROM projection.matchup_team").fetchall() == [
        ("B", 5.8, None)]


def test_0010_old_runs_have_null_swap_inputs(conn, settings, test_db):
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", settings.sqlalchemy_url(test_db))
    truncate_projection(conn)
    command.downgrade(cfg, "0009")
    try:
        conn.execute(
            "INSERT INTO projection.matchup_run (season, week, week_start, week_end, as_of, source, my_team, "
            "variance_scale, rosters_dirty) VALUES (2027, 1, '2026-10-19', '2026-10-25', '2026-10-18', 's', 'A', 2.5, "
            "false)")
    finally:
        command.upgrade(cfg, "head")
    # 0010 之前的執行沒有存試算輸入：保留為 NULL
    assert conn.execute("SELECT week_spread, method, projection_as_of FROM projection.matchup_run").fetchall() == [
        (None, None, None)]


def test_moves_trade_opp_delta_column(conn):
    assert conn.execute(
        "SELECT data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = 'projection' AND table_name = 'moves_trade' AND column_name = 'opp_delta'"
    ).fetchall() == [("double precision", "YES")]


def test_0009_keeps_main_rows_and_allows_win_win(conn, settings, test_db):
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", settings.sqlalchemy_url(test_db))
    truncate_projection(conn)
    trade = ("INSERT INTO projection.moves_trade (run_id, kind, rank, team, give_ids, get_ids, delta, dollar_diff) "
             "VALUES (%s, %s, 1, 'B', ARRAY['a1'], ARRAY['b1'], 0.3, 7.5)")
    command.downgrade(cfg, "0008")
    try:
        assert conn.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema = 'projection' "
                            "AND table_name = 'moves_trade' AND column_name = 'opp_delta'").fetchone() == (0,)
        run_id = conn.execute(
            "INSERT INTO projection.moves_run (season, source, team, my_team, variance_scale, expected_wins, "
            "category_rates, rosters_dirty) VALUES (2027, 's', 'A', 'A', 2.0, 6.0, '{}', false) RETURNING id"
        ).fetchone()[0]
        conn.execute(trade, (run_id, "main"))
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(trade, (run_id, "win_win"))
    finally:
        command.upgrade(cfg, "head")
    # 0009 之前的執行：main 列保留，opp_delta 為 NULL
    assert conn.execute("SELECT kind, delta, opp_delta FROM projection.moves_trade").fetchall() == [("main", 0.3, None)]
    conn.execute(trade, (run_id, "win_win"))
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(trade, (run_id, "other"))
    # 降版刪掉 win_win 列，main 列保留
    command.downgrade(cfg, "0008")
    try:
        assert conn.execute("SELECT kind FROM projection.moves_trade").fetchall() == [("main",)]
    finally:
        command.upgrade(cfg, "head")


def test_0011_adds_matchup_score_schema_and_downgrades(conn, settings, test_db):
    cols = """SELECT table_schema || '.' || table_name || '.' || column_name FROM information_schema.columns
              WHERE (table_schema, table_name, column_name) IN (
                ('projection', 'matchup_run', 'open_from'), ('projection', 'matchup_team', 'score_run_id'),
                ('projection', 'matchup_team', 'unavailable_reason'), ('projection', 'matchup_lineup', 'bench_gain'),
                ('raw', 'yahoo_matchup_score', 'coverage_through'))"""
    assert len(conn.execute(cols).fetchall()) == 5
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", settings.sqlalchemy_url(test_db))
    command.downgrade(cfg, "0010")
    try:
        assert conn.execute(cols).fetchall() == []
    finally:
        command.upgrade(cfg, "head")
