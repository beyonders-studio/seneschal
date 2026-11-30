"""Kits and uses: what is used up together doing one piece of work
(``kits``), each with a recipe of what one uses (``recipes.kit_id``), what was
used up at a location on a day (``uses``, ``use_kits``), what that drew, from
which lots (``use_lines``), and the ``use`` adjustments that drew it. Whether
an organization records them (``settings.kits``, off until turned on) and
what it calls a kit (``settings.kit_word``).

Revision ID: 0037
Revises: 0036
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from seneschal_core.migrations import isolate, referable, reference, stamp

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("kits", "uses", "use_kits", "use_lines")


def _id() -> sa.Column:
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True)


def _amount(name: str) -> sa.Column:
    return sa.Column(name, sa.Numeric(20, 6), nullable=False)


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE adjustment_kind ADD VALUE IF NOT EXISTS 'use'")

    op.add_column(
        "settings",
        sa.Column("kits", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("settings", sa.Column("kit_word", sa.Text(), nullable=True))

    status = postgresql.ENUM(name="item_status", create_type=False)
    columns = {
        "kits": [
            _id(),
            sa.Column("name", sa.Text(), nullable=False),
            sa.Column("status", status, nullable=False, server_default="active"),
        ],
        "uses": [
            _id(),
            sa.Column("dated_on", sa.Date(), nullable=False),
            sa.Column("location_id", sa.BigInteger(), nullable=False),
            sa.Column("member_ref", sa.Text(), nullable=True),
            sa.Column("initiative_id", sa.BigInteger(), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
        ],
        "use_kits": [
            _id(),
            sa.Column("use_id", sa.BigInteger(), nullable=False),
            sa.Column("kit_id", sa.BigInteger(), nullable=False),
            sa.Column("count", sa.Integer(), nullable=False),
        ],
        "use_lines": [
            _id(),
            sa.Column("use_id", sa.BigInteger(), nullable=False),
            sa.Column("use_kit_id", sa.BigInteger(), nullable=True),
            sa.Column("item_id", sa.BigInteger(), nullable=False),
            sa.Column("lot_id", sa.BigInteger(), nullable=True),
            _amount("quantity"),
            sa.Column("assumed", sa.Boolean(), nullable=False, server_default=sa.false()),
        ],
    }
    for table in TABLES:
        op.create_table(table, *columns[table])
        isolate(table)
        stamp(table)
        referable(table)

    op.create_unique_constraint("uq_kits_name", "kits", ["organization_id", "name"])

    op.add_column("recipes", sa.Column("kit_id", sa.BigInteger(), nullable=True))
    reference("recipes", "kit_id", "kits", ondelete="CASCADE")
    op.create_unique_constraint("uq_recipes_kit", "recipes", ["organization_id", "kit_id"])
    op.drop_constraint("ck_recipes_output", "recipes", type_="check")
    op.create_check_constraint(
        "ck_recipes_output",
        "recipes",
        "num_nonnulls(variation_id, base_id, product_id, kit_id) = 1",
    )
    op.create_check_constraint(
        "ck_recipes_kit",
        "recipes",
        "kit_id IS NULL OR (batch_quantity = 1 AND NOT by_ratio)",
    )

    reference("uses", "location_id", "locations")
    op.create_index("ix_uses_dated_on", "uses", ["organization_id", "dated_on"])

    reference("use_kits", "use_id", "uses", ondelete="CASCADE")
    reference("use_kits", "kit_id", "kits")
    op.create_unique_constraint("uq_use_kits_kit", "use_kits", ["use_id", "kit_id"])
    op.create_check_constraint("ck_use_kits_count", "use_kits", "count > 0")

    reference("use_lines", "use_id", "uses", ondelete="CASCADE")
    reference("use_lines", "use_kit_id", "use_kits", ondelete="CASCADE")
    reference("use_lines", "item_id", "items")
    reference("use_lines", "lot_id", "lots")
    op.create_index("ix_use_lines_use", "use_lines", ["organization_id", "use_id"])
    op.create_check_constraint("ck_use_lines_quantity", "use_lines", "quantity > 0")

    op.add_column("adjustments", sa.Column("use_line_id", sa.BigInteger(), nullable=True))
    reference("adjustments", "use_line_id", "use_lines", ondelete="CASCADE")
    op.create_unique_constraint("uq_adjustments_use_line_id", "adjustments", ["use_line_id"])
    op.create_check_constraint(
        "ck_adjustments_use", "adjustments", "(kind = 'use') = (use_line_id IS NOT NULL)"
    )


def downgrade() -> None:
    # Postgres keeps a type's values once added: the uses' adjustments go with
    # the uses, so that no row holds the new one, and what they drew is back
    # in stock.
    op.drop_constraint("ck_adjustments_use", "adjustments", type_="check")
    op.drop_constraint("uq_adjustments_use_line_id", "adjustments", type_="unique")
    op.drop_constraint("fk_adjustments_use_line_id", "adjustments", type_="foreignkey")
    op.execute("ALTER TABLE adjustments NO FORCE ROW LEVEL SECURITY")
    try:
        op.execute("DELETE FROM adjustments WHERE use_line_id IS NOT NULL")
    finally:
        op.execute("ALTER TABLE adjustments FORCE ROW LEVEL SECURITY")
    op.drop_column("adjustments", "use_line_id")
    # A kit's recipe goes with its kit.
    op.execute("ALTER TABLE recipes NO FORCE ROW LEVEL SECURITY")
    try:
        op.execute("DELETE FROM recipes WHERE kit_id IS NOT NULL")
    finally:
        op.execute("ALTER TABLE recipes FORCE ROW LEVEL SECURITY")
    op.drop_constraint("ck_recipes_kit", "recipes", type_="check")
    op.drop_constraint("ck_recipes_output", "recipes", type_="check")
    op.create_check_constraint(
        "ck_recipes_output", "recipes", "num_nonnulls(variation_id, base_id, product_id) = 1"
    )
    op.drop_constraint("uq_recipes_kit", "recipes", type_="unique")
    op.drop_constraint("fk_recipes_kit_id", "recipes", type_="foreignkey")
    op.drop_column("recipes", "kit_id")
    for table in reversed(TABLES):
        op.drop_table(table)
    op.drop_column("settings", "kit_word")
    op.drop_column("settings", "kits")
