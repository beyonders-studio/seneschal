"""The webhook subscription Hoard keeps in Initiative for its organization's
calendar events (``initiative_subscriptions``).

Revision ID: 0049
Revises: 0048
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from seneschal_core.migrations import isolate

revision: str = "0049"
down_revision: str | None = "0048"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "initiative_subscriptions"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("subscription_id", sa.BigInteger(), nullable=False),
        sa.Column("secret", sa.Text(), nullable=False),
        sa.Column("target_url", sa.Text(), nullable=False),
        sa.Column("plugin_install_id", sa.BigInteger(), nullable=False),
    )
    isolate(TABLE)
    op.create_unique_constraint(
        "uq_initiative_subscriptions_organization", TABLE, ["organization_id"]
    )


def downgrade() -> None:
    op.drop_table(TABLE)
