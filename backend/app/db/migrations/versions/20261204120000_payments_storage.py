"""Copy of Prisma migration 20261204120000_payments_storage.

Adds Org.subscriptionProvider, Org.subscriptionRef, Export.storageKey and the
WebhookEvent table, by running Prisma's own SQL
(prisma_sql/20261204120000_payments_storage.sql, a byte-for-byte copy).

Revision ID: 20261204120000_payments_storage
Revises: 20261203092358_init
"""

from collections.abc import Sequence

from alembic import op

from app.db.migrate import prisma_sql_statements

revision: str = "20261204120000_payments_storage"
down_revision: str | None = "20261203092358_init"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for statement in prisma_sql_statements(revision):
        op.execute(statement)


def downgrade() -> None:
    op.drop_table("WebhookEvent")
    op.drop_column("Export", "storageKey")
    op.drop_column("Org", "subscriptionRef")
    op.drop_column("Org", "subscriptionProvider")
