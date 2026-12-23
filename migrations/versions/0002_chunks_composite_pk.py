"""chunks composite pk

Revision ID: 0002
Revises: 0001
"""

from pathlib import Path

from alembic import context, op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    if context.is_offline_mode():
        op.execute(sql.rstrip().removesuffix(";"))
    else:
        op.get_bind().exec_driver_sql(sql)


def downgrade() -> None:
    # 回退要求全表的 chunk_id 唯一。若不同集合已复用 ID，PostgreSQL
    # 会拒绝建立旧主键，Alembic 的事务将恢复联合主键并保留原有数据。
    op.execute("ALTER TABLE chunks DROP CONSTRAINT chunks_pkey")
    op.execute("ALTER TABLE chunks ADD CONSTRAINT chunks_pkey PRIMARY KEY (chunk_id)")
