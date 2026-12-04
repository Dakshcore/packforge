"""Copy of Prisma migration 20261203092358_init: the first 17 tables.

Runs Prisma's own SQL (prisma_sql/20261203092358_init.sql, a byte-for-byte
copy), so a database created here is identical to one Prisma created. Never
edit the SQL file; tests/test_db_schema.py checks it against apps/api.

Revision ID: 20261203092358_init
Revises:
"""

from collections.abc import Sequence

from alembic import op

from app.db.migrate import prisma_sql_statements

revision: str = "20261203092358_init"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Children before parents, so foreign keys never block a drop.
_TABLES_IN_DROP_ORDER = [
    "Quote", "Rfq", "DesignVersion", "Design", "Project", "User", "Org",
    "ComplianceReport", "PreflightReport", "Export", "Factory", "SampleOrder",
    "ProductionOrder", "Comment", "ApprovalEvent", "LedgerEntry", "AuditEvent",
]  # fmt: skip


def upgrade() -> None:
    for statement in prisma_sql_statements(revision):
        op.execute(statement)


def downgrade() -> None:
    for table in _TABLES_IN_DROP_ORDER:
        op.drop_table(table)
