"""matchup run: 換人試算需要的參數、預測快照日與傷停復出日

Revision ID: 0010
Revises: 0009
Create Date: 2026-10-26
"""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 舊的執行沒有存這些值，保留為 NULL；projection_as_of 為 NULL 也代表用 A 季前預測
    op.execute("ALTER TABLE projection.matchup_run ADD COLUMN week_spread double precision, "
               "ADD COLUMN method text, ADD COLUMN projection_as_of date")
    op.execute("""
        CREATE TABLE projection.matchup_out (
            run_id bigint NOT NULL REFERENCES projection.matchup_run(id) ON DELETE CASCADE,
            player_id text NOT NULL,
            return_date date NOT NULL,
            PRIMARY KEY (run_id, player_id)
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE projection.matchup_out")
    op.execute("ALTER TABLE projection.matchup_run DROP COLUMN week_spread, DROP COLUMN method, "
               "DROP COLUMN projection_as_of")
