"""A sign-in reaches the person's whole account
(``seneschal_core.sign_in.create_chains``).

Sign in with Initiative no longer picks a community or an initiative. A chain
of renewals keeps the sign-in, and no member or initiative, and lives in the
organization it was opened in, under the same policy as every organization's
table. ``sign_ins`` is made again in that shape, so every live sign-in ends
once and its person signs in again.

Revision ID: 0044
Revises: 0043
"""

from collections.abc import Sequence

from seneschal_core import sign_in

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    sign_in.drop_table()
    sign_in.create_chains()


def downgrade() -> None:
    # As 0028 made it and 0031 and 0041 left it; the chains in it end here too.
    sign_in.drop_table()
    sign_in.create_table()
    sign_in.adopt_renewal_chains()
