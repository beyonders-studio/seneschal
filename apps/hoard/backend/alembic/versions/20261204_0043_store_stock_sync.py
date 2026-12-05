"""Scheduled deliveries: what a store scheduled of an order line for a later
day, such as each month of a prepaid subscription, which commits nothing
until its day (``order_line_deliveries``), with the run auto-manufacture made
it by; how much of such a line auto-manufacture has seen to so far
(``order_lines.claimed_quantity``); and how many of a store's line it
refunded once sent (``order_lines.refunded_sent``), each line's none until
its order is next copied. Also how far the reconcile has read a
store's stock, and when it last read it whole (``stores.stock_since``,
``stores.stock_whole_at``). Where the store will send part of a line from,
when that is another location than its order's (``order_line_routes``), and
what a store's draft orders reserve until a moment (``reservations``).
Whether a store's order looks like one delivery of a prepaid plan
(``orders.prepaid_delivery``), and the plan's line each of its lines
delivers part of (``order_lines.delivers_line_id``), none until the order is
next copied, with how much of a plan's line its own order sends before its
scheduled deliveries (``order_lines.first_delivery``); and whether the store counts a listing's stock
(``listings.tracked``), each counted until its product is next read.

Revision ID: 0043
Revises: 0042
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from seneschal_core.migrations import isolate, quote, referable, reference, stamp

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "order_line_deliveries"
STOCK_MARKS = ("stock_since", "stock_whole_at")
ROUTES = "order_line_routes"
RESERVATIONS = "reservations"


def upgrade() -> None:
    op.add_column("order_lines", sa.Column("claimed_quantity", sa.Numeric(20, 6), nullable=True))
    op.create_check_constraint("ck_order_lines_claimed", "order_lines", "claimed_quantity >= 0")
    op.add_column(
        "order_lines",
        sa.Column("refunded_sent", sa.Numeric(20, 6), nullable=False, server_default="0"),
    )
    op.create_check_constraint("ck_order_lines_refunded_sent", "order_lines", "refunded_sent >= 0")

    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("order_line_id", sa.BigInteger(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("quantity", sa.Numeric(20, 6), nullable=False),
        sa.Column("production_run_id", sa.BigInteger(), nullable=True),
    )
    isolate(TABLE)
    stamp(TABLE)
    referable(TABLE)
    reference(TABLE, "order_line_id", "order_lines", ondelete="CASCADE")
    # Cleared when the run is deleted, as an order line's is.
    op.execute(
        f"ALTER TABLE {quote(TABLE)} ADD CONSTRAINT fk_{TABLE}_production_run_id "
        "FOREIGN KEY (organization_id, production_run_id) "
        "REFERENCES production_runs (organization_id, id) ON DELETE SET NULL (production_run_id)"
    )
    op.create_index(f"ix_{TABLE}_production_run", TABLE, ["organization_id", "production_run_id"])
    op.create_unique_constraint(
        "uq_order_line_deliveries_external",
        TABLE,
        ["organization_id", "order_line_id", "external_id"],
    )
    op.create_check_constraint("ck_order_line_deliveries_quantity", TABLE, "quantity > 0")

    for column in STOCK_MARKS:
        op.add_column("stores", sa.Column(column, sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        ROUTES,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("order_line_id", sa.BigInteger(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("location_id", sa.BigInteger(), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column("quantity", sa.Numeric(20, 6), nullable=False),
    )
    isolate(ROUTES)
    stamp(ROUTES)
    referable(ROUTES)
    reference(ROUTES, "order_line_id", "order_lines", ondelete="CASCADE")
    reference(ROUTES, "location_id", "locations", ondelete="CASCADE")
    op.create_unique_constraint(
        "uq_order_line_routes_external", ROUTES, ["organization_id", "order_line_id", "external_id"]
    )
    op.create_index(f"ix_{ROUTES}_location", ROUTES, ["organization_id", "location_id"])
    op.create_check_constraint("ck_order_line_routes_quantity", ROUTES, "quantity > 0")

    op.create_table(
        RESERVATIONS,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("store_id", sa.BigInteger(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("location_id", sa.BigInteger(), nullable=False),
        sa.Column("quantity", sa.Numeric(20, 6), nullable=False),
        sa.Column("reserved_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("store_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    isolate(RESERVATIONS)
    stamp(RESERVATIONS)
    referable(RESERVATIONS)
    reference(RESERVATIONS, "store_id", "stores", ondelete="CASCADE")
    reference(RESERVATIONS, "item_id", "items", ondelete="CASCADE")
    reference(RESERVATIONS, "location_id", "locations", ondelete="CASCADE")
    op.create_unique_constraint(
        "uq_reservations_item",
        RESERVATIONS,
        ["organization_id", "store_id", "external_id", "item_id"],
    )
    op.create_index("ix_reservations_item", RESERVATIONS, ["organization_id", "item_id"])
    op.create_index("ix_reservations_location", RESERVATIONS, ["organization_id", "location_id"])
    op.create_index(
        "ix_reservations_until", RESERVATIONS, ["organization_id", "store_id", "reserved_until"]
    )
    op.create_check_constraint("ck_reservations_quantity", RESERVATIONS, "quantity >= 0")
    op.add_column("orders", sa.Column("parts_read_at", sa.DateTime(timezone=True), nullable=True))

    op.add_column(
        "orders",
        sa.Column("prepaid_delivery", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("order_lines", sa.Column("delivers_line_id", sa.BigInteger(), nullable=True))
    # Cleared when the plan's line goes, so the delivery holds its own again.
    op.execute(
        "ALTER TABLE order_lines ADD CONSTRAINT fk_order_lines_delivers_line_id "
        "FOREIGN KEY (organization_id, delivers_line_id) "
        "REFERENCES order_lines (organization_id, id) ON DELETE SET NULL (delivers_line_id)"
    )
    op.create_index(
        "ix_order_lines_delivers", "order_lines", ["organization_id", "delivers_line_id"]
    )
    op.add_column("order_lines", sa.Column("first_delivery", sa.Numeric(20, 6), nullable=True))
    op.add_column(
        "listings", sa.Column("tracked", sa.Boolean(), nullable=False, server_default=sa.true())
    )


def downgrade() -> None:
    op.drop_column("listings", "tracked")
    op.drop_column("order_lines", "first_delivery")
    op.drop_index("ix_order_lines_delivers", "order_lines")
    op.drop_column("order_lines", "delivers_line_id")
    op.drop_column("orders", "prepaid_delivery")
    op.drop_column("orders", "parts_read_at")
    op.drop_table(RESERVATIONS)
    op.drop_table(ROUTES)
    for column in STOCK_MARKS:
        op.drop_column("stores", column)
    op.drop_table(TABLE)
    op.drop_constraint("ck_order_lines_refunded_sent", "order_lines", type_="check")
    op.drop_column("order_lines", "refunded_sent")
    op.drop_constraint("ck_order_lines_claimed", "order_lines", type_="check")
    op.drop_column("order_lines", "claimed_quantity")
