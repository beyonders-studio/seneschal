"""Opened lots: how many days an item keeps once opened
(``materials.open_days``, ``bases.open_days``, ``products.open_days``), the
lot opened from another and the day it was opened (``lots.opened_from_id``,
``lots.opened_on``), and the ``opening`` adjustments that move stock between
them, paired as a transfer's are, both at one location: so a transfer's two
halves are now one out and one in, rather than one at each location.

Revision ID: 0036
Revises: 0035
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from seneschal_core.migrations import reference

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ITEMS = ("materials", "bases", "products")


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE adjustment_kind ADD VALUE IF NOT EXISTS 'opening'")

    for table in ITEMS:
        op.add_column(table, sa.Column("open_days", sa.Integer(), nullable=True))
        op.create_check_constraint(f"ck_{table}_open_days", table, "open_days BETWEEN 0 AND 3650")

    op.add_column("lots", sa.Column("opened_on", sa.Date(), nullable=True))
    op.add_column("lots", sa.Column("opened_from_id", sa.BigInteger(), nullable=True))
    reference("lots", "opened_from_id", "lots")
    op.create_check_constraint(
        "ck_lots_opened", "lots", "(opened_on IS NULL) = (opened_from_id IS NULL)"
    )

    op.drop_constraint("ck_adjustments_transfer", "adjustments", type_="check")
    op.create_check_constraint(
        "ck_adjustments_transfer",
        "adjustments",
        "(kind IN ('transfer', 'opening')) = (transfer_id IS NOT NULL)",
    )
    op.drop_constraint("uq_adjustments_transfer_location", "adjustments", type_="unique")
    op.execute(
        "CREATE UNIQUE INDEX uq_adjustments_transfer_half ON adjustments (transfer_id, (change > 0))"
    )


def downgrade() -> None:
    # Postgres keeps a type's values once added: the openings go, and their
    # adjustments with them, so that no row holds the new one. The stock each
    # moved stays at its location, back in the lot it was opened from; what
    # was drawn from an opened lot since is left on that lot.
    op.execute("ALTER TABLE transfers NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE adjustments NO FORCE ROW LEVEL SECURITY")
    try:
        op.execute(
            "DELETE FROM transfers WHERE id IN "
            "(SELECT transfer_id FROM adjustments WHERE kind = 'opening')"
        )
    finally:
        op.execute("ALTER TABLE adjustments FORCE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE transfers FORCE ROW LEVEL SECURITY")
    op.execute("DROP INDEX uq_adjustments_transfer_half")
    op.create_unique_constraint(
        "uq_adjustments_transfer_location", "adjustments", ["transfer_id", "location_id"]
    )
    op.drop_constraint("ck_adjustments_transfer", "adjustments", type_="check")
    op.create_check_constraint(
        "ck_adjustments_transfer", "adjustments", "(kind = 'transfer') = (transfer_id IS NOT NULL)"
    )

    op.drop_constraint("ck_lots_opened", "lots", type_="check")
    op.drop_constraint("fk_lots_opened_from_id", "lots", type_="foreignkey")
    op.drop_column("lots", "opened_from_id")
    op.drop_column("lots", "opened_on")

    for table in ITEMS:
        op.drop_constraint(f"ck_{table}_open_days", table, type_="check")
        op.drop_column(table, "open_days")
