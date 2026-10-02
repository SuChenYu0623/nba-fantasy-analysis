"""projection schema

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-03
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

STATS = ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov", "dd_rate")
CATEGORIES = ("fg_pct", "ft_pct", "tpm", "tp_pct", "pts", "reb", "ast", "stl", "blk", "tov", "dd")


def upgrade() -> None:
    op.execute("CREATE SCHEMA projection")
    stat_cols = ", ".join(f"{c} double precision NOT NULL" for c in STATS)
    op.execute(
        f"""
        CREATE TABLE projection.player_projection (
            season int NOT NULL,
            player_id text NOT NULL,
            position text NOT NULL,
            minutes double precision NOT NULL,
            games double precision NOT NULL,
            adjusted boolean NOT NULL,
            {stat_cols},
            params_hash text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (season, player_id)
        )
        """
    )
    cat_cols = ", ".join(f"{c} double precision NOT NULL" for c in CATEGORIES)
    op.execute(
        f"""
        CREATE TABLE projection.player_value (
            season int NOT NULL,
            method text NOT NULL CHECK (method IN ('z', 'g')),
            player_id text NOT NULL,
            {cat_cols},
            total double precision NOT NULL,
            rank int NOT NULL,
            dollars double precision NOT NULL,
            params_hash text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (season, method, player_id)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP SCHEMA projection CASCADE")
