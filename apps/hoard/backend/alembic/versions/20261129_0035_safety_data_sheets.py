"""Safety data sheets: whether a category's materials need one
(``categories.needs_sds``) and whether a material does
(``materials.needs_sds``, none taking its category's); what a linked file is
to its record (``document_links.role``: none, or ``sds`` on a material) and
when an SDS was revised (``document_links.revised_on``); how many years after
its revision an SDS is flagged as old (``settings.sds_review_years``, none
never); and the Chemical shape of a material's type.

Revision ID: 0035
Revises: 0034
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Each kind's shapes before this revision, and after it.
BEFORE = {
    "material": ("ingredient", "packaging"),
    "base": ("base",),
    "product": ("made", "bought", "bundle"),
}
AFTER = {**BEFORE, "material": (*BEFORE["material"], "chemical")}


def _shapes(shapes: dict[str, tuple[str, ...]]) -> str:
    return "(kind::text, shape) IN ({})".format(
        ", ".join(f"('{kind}', '{shape}')" for kind, held in shapes.items() for shape in held)
    )


def upgrade() -> None:
    op.add_column(
        "categories",
        sa.Column("needs_sds", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("materials", sa.Column("needs_sds", sa.Boolean(), nullable=True))
    op.add_column("document_links", sa.Column("role", sa.Text(), nullable=True))
    op.add_column("document_links", sa.Column("revised_on", sa.Date(), nullable=True))
    op.create_check_constraint(
        "ck_document_links_role",
        "document_links",
        "role IS NULL OR (role IN ('sds') AND material_id IS NOT NULL)",
    )
    op.add_column("settings", sa.Column("sds_review_years", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_settings_sds_review_years", "settings", "sds_review_years BETWEEN 1 AND 50"
    )
    op.drop_constraint("ck_item_types_shape", "item_types", type_="check")
    op.create_check_constraint("ck_item_types_shape", "item_types", _shapes(AFTER))


def downgrade() -> None:
    op.drop_constraint("ck_item_types_shape", "item_types", type_="check")
    # A Chemical type goes back to Packaging, which hides the same fields; the
    # item types of every organization, with their row security lifted.
    op.execute("ALTER TABLE item_types NO FORCE ROW LEVEL SECURITY")
    try:
        op.execute("UPDATE item_types SET shape = 'packaging' WHERE shape = 'chemical'")
    finally:
        op.execute("ALTER TABLE item_types FORCE ROW LEVEL SECURITY")
    op.create_check_constraint("ck_item_types_shape", "item_types", _shapes(BEFORE))
    op.drop_constraint("ck_settings_sds_review_years", "settings", type_="check")
    op.drop_column("settings", "sds_review_years")
    op.drop_constraint("ck_document_links_role", "document_links", type_="check")
    op.drop_column("document_links", "revised_on")
    op.drop_column("document_links", "role")
    op.drop_column("materials", "needs_sds")
    op.drop_column("categories", "needs_sds")
