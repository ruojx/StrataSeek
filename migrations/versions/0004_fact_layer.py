"""fact layer

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-20 16:34:05.928938

"""

from pathlib import Path

from alembic import context, op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    if context.is_offline_mode():
        op.execute(sql.rstrip().removesuffix(";"))
    else:
        op.get_bind().exec_driver_sql(sql)


def downgrade() -> None:
    """回退会移除事实层数据和集合开关，已有数据请先备份。"""
    op.execute("DROP TABLE IF EXISTS fact_extractions")
    op.execute("DROP TABLE IF EXISTS fact_mentions")
    op.execute("DROP TABLE IF EXISTS facts")
    op.execute("ALTER TABLE collections DROP COLUMN IF EXISTS facts_enabled")
