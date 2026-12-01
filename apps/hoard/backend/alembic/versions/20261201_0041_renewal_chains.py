"""Sign-in renewal chains as the plug-in SDK keeps them
(``seneschal_core.sign_in.adopt_renewal_chains``).

Revision ID: 0041
Revises: 0040
"""

from collections.abc import Sequence

from seneschal_core import sign_in

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    sign_in.adopt_renewal_chains()


def downgrade() -> None:
    sign_in.drop_renewal_chains()
