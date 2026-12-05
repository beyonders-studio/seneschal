"""A production run's labour timer: the moment it last started running
(``production_runs.timer_since``, null while paused) and the seconds it
counted before then (``production_runs.timer_seconds``).

Revision ID: 0042
Revises: 0041
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "production_runs",
        sa.Column("timer_since", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "production_runs",
        sa.Column("timer_seconds", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_check_constraint("ck_production_runs_timer", "production_runs", "timer_seconds >= 0")


def downgrade() -> None:
    op.drop_constraint("ck_production_runs_timer", "production_runs", type_="check")
    op.drop_column("production_runs", "timer_seconds")
    op.drop_column("production_runs", "timer_since")
