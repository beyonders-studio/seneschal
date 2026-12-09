"""What each subscription Hoard keeps in Initiative hears: its calendar
events, as before, or a borrowed store's changes, one of each per
organization (``initiative_subscriptions.hears``).

Revision ID: 0051
Revises: 0050
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0051"
down_revision: str | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "initiative_subscriptions"
HEARING = postgresql.ENUM("calendar", "store", name="hearing")


def upgrade() -> None:
    HEARING.create(op.get_bind())
    op.add_column(
        TABLE,
        sa.Column(
            "hears",
            postgresql.ENUM(name="hearing", create_type=False),
            nullable=False,
            server_default="calendar",
        ),
    )
    op.alter_column(TABLE, "hears", server_default=None)
    op.drop_constraint("uq_initiative_subscriptions_organization", TABLE, type_="unique")
    op.create_unique_constraint(
        "uq_initiative_subscriptions_hears", TABLE, ["organization_id", "hears"]
    )


def downgrade() -> None:
    op.execute(sa.text(f"DELETE FROM {TABLE} WHERE hears <> 'calendar'"))
    op.drop_constraint("uq_initiative_subscriptions_hears", TABLE, type_="unique")
    op.create_unique_constraint(
        "uq_initiative_subscriptions_organization", TABLE, ["organization_id"]
    )
    op.drop_column(TABLE, "hears")
    HEARING.drop(op.get_bind())
