"""Expiry warnings: how many days before a lot expires it is flagged as
expiring soon, for the organization (``settings.warn_days``, 30 until set), a
category, and a material, a base or a product (``warn_days``, none taking the
next out); and the expiry each lot's ``lot-expiring`` and ``lot-expired``
events were last recorded for (``lots.expiring_sent_for``,
``lots.expired_sent_for``).

A lot already past its expiry, with stock left, is recorded as sent
``lot-expired`` for that date, so the first upkeep doesn't send one for every
lot that expired before Hoard warned of any.

Revision ID: 0033
Revises: 0032
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The check every warning keeps, as ``hoard.records.WARN_DAYS_CHECK``.
CHECK = "warn_days BETWEEN 0 AND 3650"
#: The tables whose records may name their own warning.
NAMED = ("categories", "materials", "bases", "products")


def upgrade() -> None:
    op.add_column(
        "settings",
        sa.Column("warn_days", sa.Integer(), nullable=False, server_default=sa.text("30")),
    )
    op.create_check_constraint("ck_settings_warn_days", "settings", CHECK)
    for table in NAMED:
        op.add_column(table, sa.Column("warn_days", sa.Integer(), nullable=True))
        op.create_check_constraint(f"ck_{table}_warn_days", table, CHECK)
    op.add_column("lots", sa.Column("expiring_sent_for", sa.Date(), nullable=True))
    op.add_column("lots", sa.Column("expired_sent_for", sa.Date(), nullable=True))
    # The lots of every organization, with their row security lifted while
    # this writes them.
    op.execute("ALTER TABLE lots NO FORCE ROW LEVEL SECURITY")
    try:
        op.execute(
            "UPDATE lots SET expired_sent_for = expires_on "
            "WHERE expires_on < CURRENT_DATE AND balance > 0"
        )
    finally:
        op.execute("ALTER TABLE lots FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_column("lots", "expired_sent_for")
    op.drop_column("lots", "expiring_sent_for")
    for table in reversed(NAMED):
        op.drop_constraint(f"ck_{table}_warn_days", table, type_="check")
        op.drop_column(table, "warn_days")
    op.drop_constraint("ck_settings_warn_days", "settings", type_="check")
    op.drop_column("settings", "warn_days")
