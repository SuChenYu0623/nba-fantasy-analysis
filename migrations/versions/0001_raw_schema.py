"""raw schema

Revision ID: 0001
Revises:
Create Date: 2026-10-02
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

KEYED_TABLES = {
    "espn_scoreboard": ("game_date", "date"),
    "espn_game_summary": ("event_id", "text"),
    "espn_team_roster": ("team_id", "text"),
}
SNAPSHOT_TABLES = ("espn_injuries", "espn_news")
COMMON_COLUMNS = """
    fetched_at timestamptz NOT NULL DEFAULT now(),
    source_url text NOT NULL,
    payload jsonb NOT NULL,
    payload_sha256 text NOT NULL
"""


def upgrade() -> None:
    op.execute("CREATE SCHEMA raw")
    for table, (key, key_type) in KEYED_TABLES.items():
        op.execute(
            f"CREATE TABLE raw.{table} (id bigserial PRIMARY KEY, {key} {key_type} NOT NULL, {COMMON_COLUMNS})"
        )
        op.execute(f"CREATE INDEX ix_{table}_key_fetched ON raw.{table} ({key}, fetched_at DESC, id DESC)")
    for table in SNAPSHOT_TABLES:
        op.execute(f"CREATE TABLE raw.{table} (id bigserial PRIMARY KEY, {COMMON_COLUMNS})")
        op.execute(f"CREATE INDEX ix_{table}_fetched ON raw.{table} (fetched_at DESC, id DESC)")
    op.execute(
        """
        CREATE TABLE raw.ingest_run (
            id bigserial PRIMARY KEY,
            command text NOT NULL,
            args jsonb NOT NULL DEFAULT '{}',
            started_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            status text NOT NULL CHECK (status IN ('running', 'success', 'partial', 'failed')),
            counts jsonb NOT NULL DEFAULT '{}',
            errors jsonb NOT NULL DEFAULT '[]'
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP SCHEMA raw CASCADE")
