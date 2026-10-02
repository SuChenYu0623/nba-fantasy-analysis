import hashlib
import json

from psycopg.types.json import Jsonb

KEYED_TABLES = {
    "espn_scoreboard": "game_date",
    "espn_game_summary": "event_id",
    "espn_team_roster": "team_id",
}
SNAPSHOT_TABLES = ("espn_injuries", "espn_news")
VOLATILE_KEYS = ("timestamp",)


def payload_hash(payload: dict) -> str:
    stable = {k: v for k, v in payload.items() if k not in VOLATILE_KEYS}
    encoded = json.dumps(stable, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def insert_keyed(conn, table: str, key, url: str, payload: dict) -> bool:
    key_col = KEYED_TABLES[table]
    digest = payload_hash(payload)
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


def finish_run(conn, run_id: int, status: str, counts: dict, errors: list) -> None:
    conn.execute(
        "UPDATE raw.ingest_run SET status = %s, counts = %s, errors = %s, finished_at = now() WHERE id = %s",
        (status, Jsonb(counts), Jsonb(errors), run_id),
    )
