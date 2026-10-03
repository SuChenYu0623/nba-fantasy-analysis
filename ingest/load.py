import hashlib
import json
from datetime import date

from psycopg.types.json import Jsonb

KEYED_TABLES = {
    "espn_scoreboard": "game_date",
    "espn_game_summary": "event_id",
    "espn_team_roster": "team_id",
    "espn_athlete": "athlete_id",
}
SNAPSHOT_TABLES = ("espn_injuries", "espn_news")
VOLATILE_KEYS = ("timestamp",)


def payload_hash(payload: dict, table: str | None = None) -> str:
    stable = {k: v for k, v in payload.items() if k not in VOLATILE_KEYS}
    if table == "espn_scoreboard":  # 票務數量每次抓都在變，不代表賽程有異動
        stable["events"] = [
            {**ev, "competitions": [{k: v for k, v in c.items() if k != "tickets"} for c in ev.get("competitions", [])]}
            for ev in stable.get("events", [])
        ]
    encoded = json.dumps(stable, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def insert_keyed(conn, table: str, key, url: str, payload: dict) -> bool:
    key_col = KEYED_TABLES[table]
    digest = payload_hash(payload, table)
    latest = conn.execute(
        f"SELECT payload_sha256 FROM raw.{table} WHERE {key_col} = %s ORDER BY fetched_at DESC, id DESC LIMIT 1",
        (key,),
    ).fetchone()
    if latest and latest[0] == digest:
        return False
    conn.execute(
        f"INSERT INTO raw.{table} ({key_col}, source_url, payload, payload_sha256) VALUES (%s, %s, %s, %s)",
        (key, url, Jsonb(payload), digest),
    )
    return True


def insert_snapshot(conn, table: str, url: str, payload: dict) -> None:
    if table not in SNAPSHOT_TABLES:
        raise ValueError(f"{table} is not a snapshot table")
    conn.execute(
        f"INSERT INTO raw.{table} (source_url, payload, payload_sha256) VALUES (%s, %s, %s)",
        (url, Jsonb(payload), payload_hash(payload)),
    )


def start_run(conn, command: str, args: dict) -> int:
    return conn.execute(
        "INSERT INTO raw.ingest_run (command, args, status) VALUES (%s, %s, 'running') RETURNING id",
        (command, Jsonb(args)),
    ).fetchone()[0]


def finish_run(conn, run_id: int, status: str, counts: dict, errors: list, notes: dict | None = None) -> None:
    """結束一次執行；notes 非空時併入 args。"""
    conn.execute(
        "UPDATE raw.ingest_run SET status = %s, counts = %s, errors = %s, finished_at = now() WHERE id = %s",
        (status, Jsonb(counts), Jsonb(errors), run_id),
    )
    if notes:
        conn.execute("UPDATE raw.ingest_run SET args = args || %s WHERE id = %s", (Jsonb(notes), run_id))


LATEST_EVENTS_SQL = """
    SELECT DISTINCT ON (e.value->>'id')
        e.value->>'id' AS event_id,
        s.game_date,
        COALESCE((e.value->'status'->'type'->>'completed')::boolean, false) AS completed
    FROM raw.espn_scoreboard s
    CROSS JOIN LATERAL jsonb_array_elements(s.payload->'events') AS e(value)
    ORDER BY e.value->>'id', s.fetched_at DESC, s.id DESC
"""


def scoreboard_settled(conn, start: date, end: date) -> dict[date, bool]:
    rows = conn.execute(
        """
        SELECT game_date, NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(payload->'events') AS e(value)
            WHERE NOT COALESCE((e.value->'status'->'type'->>'completed')::boolean, false)
        )
        FROM (
            SELECT DISTINCT ON (game_date) game_date, payload
            FROM raw.espn_scoreboard
            WHERE game_date BETWEEN %s AND %s
            ORDER BY game_date, fetched_at DESC, id DESC
        ) latest
        """,
        (start, end),
    ).fetchall()
    return {d: settled for d, settled in rows}


def completed_events(conn, start: date, end: date) -> list[str]:
    rows = conn.execute(
        f"SELECT event_id FROM ({LATEST_EVENTS_SQL}) ev "
        "WHERE completed AND game_date BETWEEN %s AND %s ORDER BY event_id",
        (start, end),
    ).fetchall()
    return [r[0] for r in rows]


def events_missing_summary(conn, start: date, end: date) -> list[str]:
    rows = conn.execute(
        f"""
        SELECT event_id FROM ({LATEST_EVENTS_SQL}) ev
        WHERE completed AND game_date BETWEEN %s AND %s
          AND NOT EXISTS (
            SELECT 1 FROM raw.espn_game_summary g
            WHERE g.event_id = ev.event_id
              AND COALESCE((g.payload->'header'->'competitions'->0->'status'->'type'->>'completed')::boolean, false)
          )
        ORDER BY event_id
        """,
        (start, end),
    ).fetchall()
    return [r[0] for r in rows]


def athletes_missing_bio(conn) -> list[str]:
    """出現在 box score、但 raw 裡還沒有出生日期（現役名單或 espn_athlete 皆無）的球員。"""
    rows = conn.execute(
        """
        WITH box AS (
            SELECT DISTINCT a.value->'athlete'->>'id' AS athlete_id
            FROM (
                SELECT DISTINCT ON (event_id) payload
                FROM raw.espn_game_summary
                ORDER BY event_id, fetched_at DESC, id DESC
            ) s
            CROSS JOIN LATERAL jsonb_array_elements(s.payload->'boxscore'->'players') AS t(value)
            CROSS JOIN LATERAL jsonb_array_elements(t.value->'statistics'->0->'athletes') AS a(value)
            WHERE a.value->'athlete'->>'id' IS NOT NULL
        ),
        roster AS (
            SELECT DISTINCT a.value->>'id' AS athlete_id
            FROM (
                SELECT DISTINCT ON (team_id) payload
                FROM raw.espn_team_roster
                ORDER BY team_id, fetched_at DESC, id DESC
            ) r
            CROSS JOIN LATERAL jsonb_array_elements(r.payload->'athletes') AS a(value)
            WHERE a.value->>'dateOfBirth' IS NOT NULL
        )
        SELECT b.athlete_id FROM box b
        WHERE NOT EXISTS (SELECT 1 FROM roster r WHERE r.athlete_id = b.athlete_id)
          AND NOT EXISTS (SELECT 1 FROM raw.espn_athlete e WHERE e.athlete_id = b.athlete_id)
        ORDER BY b.athlete_id
        """
    ).fetchall()
    return [r[0] for r in rows]
