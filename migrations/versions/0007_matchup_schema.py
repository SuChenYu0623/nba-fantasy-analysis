"""matchup schema

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-04
"""
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE projection.matchup_run (
            id bigserial PRIMARY KEY,
            season int NOT NULL,
            week int NOT NULL,
            week_start date NOT NULL,
            week_end date NOT NULL,
            run_at timestamptz NOT NULL DEFAULT now(),
            as_of date NOT NULL,
            source text NOT NULL,
            my_team text NOT NULL,
            variance_scale double precision NOT NULL,
            rosters_dirty boolean NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE projection.matchup_team (
            run_id bigint NOT NULL REFERENCES projection.matchup_run (id) ON DELETE CASCADE,
            team text NOT NULL,
            opponent text,
            expected_wins double precision,
            games_played int NOT NULL,
            games_remaining int NOT NULL,
            PRIMARY KEY (run_id, team)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE projection.matchup_category (
            run_id bigint NOT NULL REFERENCES projection.matchup_run (id) ON DELETE CASCADE,
            team text NOT NULL,
            category text NOT NULL,
            actual double precision,
            projected double precision,
            win_prob double precision,
            PRIMARY KEY (run_id, team, category)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE projection.matchup_lineup (
            run_id bigint NOT NULL REFERENCES projection.matchup_run (id) ON DELETE CASCADE,
            team text NOT NULL,
            game_date date NOT NULL,
            player_id text NOT NULL,
            slot text NOT NULL CHECK (slot IN ('PG', 'SG', 'G', 'SF', 'PF', 'F', 'C', 'Util', 'BN')),
            recommended boolean NOT NULL,
            PRIMARY KEY (run_id, team, game_date, player_id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE projection.matchup_stream (
            run_id bigint NOT NULL REFERENCES projection.matchup_run (id) ON DELETE CASCADE,
            team text NOT NULL,
            rank int NOT NULL,
            add_id text NOT NULL,
            drop_id text NOT NULL,
            add_games int NOT NULL,
            delta double precision NOT NULL,
            gain_cat text,
            loss_cat text,
            PRIMARY KEY (run_id, team, rank)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE projection.matchup_stream, projection.matchup_lineup, projection.matchup_category, "
               "projection.matchup_team, projection.matchup_run")
