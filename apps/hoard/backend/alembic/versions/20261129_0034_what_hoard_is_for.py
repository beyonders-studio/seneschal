"""What Hoard is for: whether an organization makes things
(``settings.making``: bases, recipes and production runs) and sells things
(``settings.selling``: products, orders and stores). Each is on until an
admin, or the setup chosen first, turns it off.

Revision ID: 0034
Revises: 0033
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for column in ("making", "selling"):
        op.add_column(
            "settings",
            sa.Column(column, sa.Boolean(), nullable=False, server_default=sa.true()),
        )


def downgrade() -> None:
    for column in ("selling", "making"):
        op.drop_column("settings", column)
