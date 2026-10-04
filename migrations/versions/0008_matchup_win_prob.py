"""matchup weekly win probability

Revision ID: 0008
Revises: 0007
Create Date: 2026-10-04
"""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE projection.matchup_team ADD COLUMN win_prob_week double precision")


def downgrade() -> None:
    op.execute("ALTER TABLE projection.matchup_team DROP COLUMN win_prob_week")
