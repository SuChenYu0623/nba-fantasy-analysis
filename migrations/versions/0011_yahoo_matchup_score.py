"""Yahoo 當週真實比分、陣容鎖定起算日與坐板凳增量

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-09
"""
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE raw.yahoo_matchup_score (
            run_id bigint NOT NULL REFERENCES raw.ingest_run(id) ON DELETE CASCADE,
            season int NOT NULL,
            week int NOT NULL,
            team text NOT NULL,
            coverage_through date NOT NULL,
            fgm double precision NOT NULL, fga double precision NOT NULL,
            ftm double precision NOT NULL, fta double precision NOT NULL,
            tpm double precision NOT NULL, tpa double precision NOT NULL,
            pts double precision NOT NULL, reb double precision NOT NULL, ast double precision NOT NULL,
            stl double precision NOT NULL, blk double precision NOT NULL, tov double precision NOT NULL,
            dd double precision NOT NULL,
            PRIMARY KEY (run_id, team)
        )
    """)
    # 舊的執行沒有這些值，保留為 NULL；open_from 為 NULL 視同 as_of + 1
    op.execute("ALTER TABLE projection.matchup_run ADD COLUMN open_from date")
    op.execute("ALTER TABLE projection.matchup_team ADD COLUMN score_run_id bigint, "
               "ADD COLUMN unavailable_reason text")
    # 只有建議坐板凳的列才有值：當天本週勝率增量
    op.execute("ALTER TABLE projection.matchup_lineup ADD COLUMN bench_gain double precision")


def downgrade() -> None:
    op.execute("ALTER TABLE projection.matchup_lineup DROP COLUMN bench_gain")
    op.execute("ALTER TABLE projection.matchup_team DROP COLUMN score_run_id, DROP COLUMN unavailable_reason")
    op.execute("ALTER TABLE projection.matchup_run DROP COLUMN open_from")
    op.execute("DROP TABLE raw.yahoo_matchup_score")
