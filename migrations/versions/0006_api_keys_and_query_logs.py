"""api keys and query logs

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-23 11:52:14.047830

"""

from pathlib import Path

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).parent / "0006_api.sql").read_text(encoding="utf-8")
    if op.get_context().as_sql:
        op.execute(sql.rstrip().removesuffix(";"))
    else:
        op.get_bind().exec_driver_sql(sql)


def downgrade() -> None:
    """回退会移除调用方凭证记录与查询日志，已有数据需先备份。"""
    op.execute("DROP TABLE IF EXISTS query_logs")
    op.execute("DROP TABLE IF EXISTS api_keys")
