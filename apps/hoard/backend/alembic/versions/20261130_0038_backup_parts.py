"""Backup parts: Hoard's own part of a community's backup, or of its restore,
as the hook that named it said, for the job that uploads or writes it
(``seneschal_core.parts``).

Revision ID: 0038
Revises: 0037
"""

from collections.abc import Sequence

from seneschal_core import parts

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    parts.create_table()


def downgrade() -> None:
    parts.drop_table()
