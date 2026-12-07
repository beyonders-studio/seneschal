"""Where a store's order was sold: whether in person, at the store's point of
sale, and the store's id for the location it was rung up at
(``orders.in_person``, ``orders.retail_location``), so that planning counts
what sells online apart from what sells at events.

Every store reads its orders again on its next reconcile, which marks those
sold in person.

Revision ID: 0046
Revises: 0045
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "orders",
        sa.Column("in_person", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("orders", sa.Column("retail_location", sa.Text(), nullable=True))

    # A store with no stamp reads every order its reconcile can (``hoard.sync``).
    op.execute("ALTER TABLE stores NO FORCE ROW LEVEL SECURITY")
    try:
        op.execute("UPDATE stores SET orders_since = NULL WHERE imported_at IS NOT NULL")
    finally:
        op.execute("ALTER TABLE stores FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_column("orders", "retail_location")
    op.drop_column("orders", "in_person")
