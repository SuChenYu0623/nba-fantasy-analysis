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


def _scoreboard(tickets, status="STATUS_SCHEDULED"):
    return {
        "events": [
            {
                "id": "1",
                "status": {"type": {"name": status}},
                "competitions": [{"id": "1", "tickets": [{"numberAvailable": tickets}]}],
            }
        ]
    }


def test_scoreboard_hash_ignores_competition_tickets(conn):
    d = date(2026, 10, 14)
    assert insert_keyed(conn, "espn_scoreboard", d, "u", _scoreboard(100)) is True
    assert insert_keyed(conn, "espn_scoreboard", d, "u", _scoreboard(97)) is False
    assert count(conn, "espn_scoreboard") == 1


def test_scoreboard_hash_still_sees_real_changes(conn):
    d = date(2026, 10, 14)
    insert_keyed(conn, "espn_scoreboard", d, "u", _scoreboard(100))
    assert insert_keyed(conn, "espn_scoreboard", d, "u", _scoreboard(100, status="STATUS_POSTPONED")) is True


def test_scoreboard_storage_keeps_tickets(conn):
    insert_keyed(conn, "espn_scoreboard", date(2026, 10, 14), "u", _scoreboard(100))
    stored = conn.execute("SELECT payload FROM raw.espn_scoreboard").fetchone()[0]
    assert stored["events"][0]["competitions"][0]["tickets"] == [{"numberAvailable": 100}]


def test_tickets_key_elsewhere_still_counts(conn):
    a = {"boxscore": {}, "events": [{"competitions": [{"tickets": 1}]}]}
    b = {"boxscore": {}, "events": [{"competitions": [{"tickets": 2}]}]}
    assert insert_keyed(conn, "espn_game_summary", "401", "u", a) is True
    assert insert_keyed(conn, "espn_game_summary", "401", "u", b) is True
    assert insert_keyed(conn, "espn_team_roster", "1", "u", {"tickets": 1}) is True
    assert insert_keyed(conn, "espn_team_roster", "1", "u", {"tickets": 2}) is True


def test_athletes_missing_bio(conn):
    from ingest.load import athletes_missing_bio
    from tests.support import fixture_json

    insert_keyed(conn, "espn_game_summary", "401810831", "u", fixture_json("summary_401810831.json"))
    box_ids = sorted({
        a["athlete"]["id"]
        for t in fixture_json("summary_401810831.json")["boxscore"]["players"]
        for a in t["statistics"][0]["athletes"]
        if a["athlete"].get("id")
    })
    roster = {
        "athletes": [
            {"id": box_ids[1], "dateOfBirth": "1990-01-01T08:00Z"},  # 名單有出生日期 -> 排除
            {"id": box_ids[2]},  # 名單無出生日期 -> 仍需補抓
            {"dateOfBirth": "1992-01-01T08:00Z"},  # 無 id 的列不可讓結果變空
        ]
    }
    insert_keyed(conn, "espn_team_roster", "1", "u", roster)
    insert_keyed(conn, "espn_athlete", box_ids[0], "u", {"id": box_ids[0], "dateOfBirth": "1991-01-01T08:00Z"})

    assert athletes_missing_bio(conn) == box_ids[2:]
