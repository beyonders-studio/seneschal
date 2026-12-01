"""Statement versions in 64 bits: billing numbers them by the microsecond
(``seneschal_core.migrations.widen_statement_version``).

Revision ID: 0039
Revises: 0038
"""

from collections.abc import Sequence

from seneschal_core import migrations

revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    migrations.widen_statement_version()


def downgrade() -> None:
    migrations.narrow_statement_version()
