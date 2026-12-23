"""neighbor index

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-19 20:17:37.710937

"""

from pathlib import Path

from alembic import context, op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    if context.is_offline_mode():
        op.execute(sql.rstrip().removesuffix(";"))
    else:
        op.get_bind().exec_driver_sql(sql)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS chunks_neighbors")
    op.execute(
        "CREATE INDEX chunks_neighbors ON chunks (document_id, heading_path, ord) WHERE level = 0"
    )
