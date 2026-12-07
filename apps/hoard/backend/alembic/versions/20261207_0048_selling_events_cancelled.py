"""When Hoard found a selling event's calendar event deleted, which cancels it
(``selling_events.cancelled_at``), and the selling events by when they end,
which each reconcile reads again while they're not over.

Revision ID: 0048
Revises: 0047
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0048"
down_revision: str | None = "0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "selling_events", sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index("ix_selling_events_ends", "selling_events", ["organization_id", "ends_at"])


def downgrade() -> None:
    op.drop_index("ix_selling_events_ends", table_name="selling_events")
    op.drop_column("selling_events", "cancelled_at")
