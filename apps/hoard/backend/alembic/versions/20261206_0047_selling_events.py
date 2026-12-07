"""The Initiative calendar events the organization sells at, and what it
expects of each (``selling_events``).

Revision ID: 0047
Revises: 0046
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from seneschal_core.migrations import isolate, quote, stamp

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "selling_events"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("event_id", sa.BigInteger(), nullable=False),
        sa.Column("initiative_id", sa.BigInteger(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attendance_low", sa.Integer(), nullable=True),
        sa.Column("attendance_high", sa.Integer(), nullable=True),
        sa.Column("tables", sa.Integer(), nullable=True),
        sa.Column("store_location_id", sa.BigInteger(), nullable=True),
        sa.Column("prep_days", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "attendance_low >= 0 AND attendance_high >= 0 AND attendance_high >= attendance_low"
            " AND tables >= 0 AND prep_days >= 0",
            name="ck_selling_events_counts",
        ),
    )
    isolate(TABLE)
    stamp(TABLE)
    # Cleared when the store no longer has the location.
    op.execute(
        f"ALTER TABLE {quote(TABLE)} ADD CONSTRAINT fk_{TABLE}_store_location_id "
        "FOREIGN KEY (organization_id, store_location_id) "
        "REFERENCES store_locations (organization_id, id) ON DELETE SET NULL (store_location_id)"
    )
    op.create_unique_constraint("uq_selling_events_event", TABLE, ["organization_id", "event_id"])


def downgrade() -> None:
    op.drop_table(TABLE)
