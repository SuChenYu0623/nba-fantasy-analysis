"""moves trade: win-win kind and opponent delta

Revision ID: 0009
Revises: 0008
Create Date: 2026-10-04
"""
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0005 的欄位 CHECK 由 PostgreSQL 自動命名為 moves_trade_kind_check；main 保留給 0009 之前的歷史紀錄
    op.execute("ALTER TABLE projection.moves_trade DROP CONSTRAINT moves_trade_kind_check")
    op.execute("ALTER TABLE projection.moves_trade ADD CONSTRAINT moves_trade_kind_check "
               "CHECK (kind IN ('main', 'win_win', 'near_even'))")
    op.execute("ALTER TABLE projection.moves_trade ADD COLUMN opp_delta double precision")


def downgrade() -> None:
    # 0008 的 CHECK 不允許 win_win：先刪掉這些列
    op.execute("DELETE FROM projection.moves_trade WHERE kind = 'win_win'")
    op.execute("ALTER TABLE projection.moves_trade DROP COLUMN opp_delta")
    op.execute("ALTER TABLE projection.moves_trade DROP CONSTRAINT moves_trade_kind_check")
    op.execute("ALTER TABLE projection.moves_trade ADD CONSTRAINT moves_trade_kind_check "
               "CHECK (kind IN ('main', 'near_even'))")
