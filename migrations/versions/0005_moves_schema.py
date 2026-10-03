"""moves schema

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-03
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE projection.moves_run (
            id bigserial PRIMARY KEY,
            season int NOT NULL,
            run_at timestamptz NOT NULL DEFAULT now(),
            source text NOT NULL,
            as_of date,
            my_team text NOT NULL,
            variance_scale double precision NOT NULL,
            expected_wins double precision NOT NULL,
            category_rates jsonb NOT NULL,
            rosters_dirty boolean NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE projection.moves_waiver (
            run_id bigint NOT NULL REFERENCES projection.moves_run (id) ON DELETE CASCADE,
            rank int NOT NULL,
            add_id text NOT NULL,
            drop_id text NOT NULL,
            delta double precision NOT NULL,
            gain_cat text,
            loss_cat text,
            PRIMARY KEY (run_id, rank)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE projection.moves_trade (
            run_id bigint NOT NULL REFERENCES projection.moves_run (id) ON DELETE CASCADE,
            kind text NOT NULL CHECK (kind IN ('main', 'near_even')),
            rank int NOT NULL,
            team text NOT NULL,
            give_ids text[] NOT NULL,
            get_ids text[] NOT NULL,
            fill_id text,
            drop_id text,
            delta double precision NOT NULL,
            gain_cat text,
            loss_cat text,
            dollar_diff double precision NOT NULL,
            PRIMARY KEY (run_id, kind, rank)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE projection.moves_missing (
            run_id bigint NOT NULL REFERENCES projection.moves_run (id) ON DELETE CASCADE,
            player_id text NOT NULL,
            team text NOT NULL,
            PRIMARY KEY (run_id, player_id)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE projection.moves_missing, projection.moves_trade, projection.moves_waiver, projection.moves_run")
