"""Emails a member forwards to Hoard's address, each kept as it was received
with the purchase it is about, or none while it waits for one (``emails``).

Revision ID: 0045
Revises: 0044
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from seneschal_core.migrations import isolate, quote, stamp

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "emails"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("purchase_id", sa.BigInteger(), nullable=True),
        sa.Column("digest", sa.LargeBinary(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("sender", sa.Text(), nullable=True),
        sa.Column("attachments", JSONB(), nullable=False),
        sa.Column("message", sa.LargeBinary(), nullable=False),
    )
    isolate(TABLE)
    stamp(TABLE)
    # Cleared when the purchase is deleted, so the email waits for another.
    op.execute(
        f"ALTER TABLE {quote(TABLE)} ADD CONSTRAINT fk_{TABLE}_purchase_id "
        "FOREIGN KEY (organization_id, purchase_id) "
        "REFERENCES purchases (organization_id, id) ON DELETE SET NULL (purchase_id)"
    )
    op.create_unique_constraint("uq_emails_digest", TABLE, ["organization_id", "digest"])
    op.create_index("ix_emails_purchase", TABLE, ["organization_id", "purchase_id"])


def downgrade() -> None:
    op.drop_table(TABLE)
