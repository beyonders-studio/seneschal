"""The orders sold in person by store location and day, which a selling
event's sales are read from (``hoard.forecasts``).

Revision ID: 0050
Revises: 0049
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0050"
down_revision: str | None = "0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_orders_in_person",
        "orders",
        ["organization_id", "store_id", "retail_location", "ordered_on"],
        postgresql_where=sa.text("in_person"),
    )


def downgrade() -> None:
    op.drop_index("ix_orders_in_person", table_name="orders")
