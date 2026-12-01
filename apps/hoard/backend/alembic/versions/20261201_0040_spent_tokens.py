"""The record of spent tokens: every token Initiative sends is taken once
(``seneschal_core.migrations.create_spent_tokens``).

Revision ID: 0040
Revises: 0039
"""

from collections.abc import Sequence

from seneschal_core import migrations

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    migrations.create_spent_tokens()


def downgrade() -> None:
    migrations.drop_spent_tokens()
