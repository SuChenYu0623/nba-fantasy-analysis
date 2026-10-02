"""raw.espn_athlete

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-03
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE raw.espn_athlete (
            id bigserial PRIMARY KEY,
            athlete_id text NOT NULL,
            fetched_at timestamptz NOT NULL DEFAULT now(),
            source_url text NOT NULL,
            payload jsonb NOT NULL,
            payload_sha256 text NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX ix_espn_athlete_key_fetched ON raw.espn_athlete (athlete_id, fetched_at DESC, id DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE raw.espn_athlete")
