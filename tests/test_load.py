from datetime import date

from ingest.load import finish_run, insert_keyed, insert_snapshot, payload_hash, start_run


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM raw.{table}").fetchone()[0]


def test_payload_hash_ignores_top_level_timestamp_only():
    a = {"timestamp": "2026-10-02T01:00:00Z", "athletes": [{"id": "1"}]}
    b = {"timestamp": "2026-10-03T01:00:00Z", "athletes": [{"id": "1"}]}
    c = {"timestamp": "2026-10-03T01:00:00Z", "athletes": [{"id": "2"}]}
    assert payload_hash(a) == payload_hash(b)
    assert payload_hash(a) != payload_hash(c)


def test_keyed_insert_skips_identical_latest(conn):
    payload = {"events": [{"id": "1"}]}
    assert insert_keyed(conn, "espn_scoreboard", date(2026, 3, 15), "u1", payload) is True
    assert insert_keyed(conn, "espn_scoreboard", date(2026, 3, 15), "u1", payload) is False
    assert count(conn, "espn_scoreboard") == 1


def test_keyed_insert_keeps_new_version(conn):
    insert_keyed(conn, "espn_game_summary", "401", "u", {"boxscore": {"v": 1}})
    assert insert_keyed(conn, "espn_game_summary", "401", "u", {"boxscore": {"v": 2}}) is True
    assert count(conn, "espn_game_summary") == 2


def test_keyed_insert_compares_against_latest_only(conn):
    insert_keyed(conn, "espn_game_summary", "401", "u", {"boxscore": {"v": 1}})
    insert_keyed(conn, "espn_game_summary", "401", "u", {"boxscore": {"v": 2}})
    # 回到 v1 的內容：和最新一筆（v2）不同，必須寫入
    assert insert_keyed(conn, "espn_game_summary", "401", "u", {"boxscore": {"v": 1}}) is True


def test_keyed_insert_ignores_timestamp(conn):
    insert_keyed(conn, "espn_team_roster", "1", "u", {"timestamp": "t1", "athletes": []})
    assert insert_keyed(conn, "espn_team_roster", "1", "u", {"timestamp": "t2", "athletes": []}) is False
    assert count(conn, "espn_team_roster") == 1


def test_keys_are_independent(conn):
    insert_keyed(conn, "espn_team_roster", "1", "u", {"athletes": []})
    assert insert_keyed(conn, "espn_team_roster", "2", "u", {"athletes": []}) is True


def test_snapshot_always_inserts(conn):
    insert_snapshot(conn, "espn_injuries", "u", {"injuries": []})
    insert_snapshot(conn, "espn_injuries", "u", {"injuries": []})
    assert count(conn, "espn_injuries") == 2


def test_ingest_run_lifecycle(conn):
    run_id = start_run(conn, "backfill", {"season": 2026})
    row = conn.execute("SELECT status, args FROM raw.ingest_run WHERE id = %s", (run_id,)).fetchone()
    assert row == ("running", {"season": 2026})

    finish_run(conn, run_id, "partial", {"espn_scoreboard": 3}, [{"table": "espn_game_summary", "key": "1"}])
    row = conn.execute(
        "SELECT status, counts, errors, finished_at IS NOT NULL FROM raw.ingest_run WHERE id = %s", (run_id,)
    ).fetchone()
    assert row == ("partial", {"espn_scoreboard": 3}, [{"table": "espn_game_summary", "key": "1"}], True)
