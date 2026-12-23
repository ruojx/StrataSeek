"""eval tables

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-21 14:14:17.335727

"""

from pathlib import Path

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).parent / "0005_eval.sql").read_text(encoding="utf-8")
    if op.get_context().as_sql:
        op.execute(sql.rstrip().removesuffix(";"))
    else:
        op.get_bind().exec_driver_sql(sql)


def downgrade() -> None:
    """回退会移除标注集和历史评测数据，已有数据需先备份。"""
    op.execute("DROP TABLE IF EXISTS eval_results")
    op.execute("DROP TABLE IF EXISTS eval_runs")
    op.execute("DROP TABLE IF EXISTS eval_queries")
