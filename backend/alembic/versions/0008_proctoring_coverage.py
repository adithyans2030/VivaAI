"""Proctoring coverage: per-subject mode, server-timed heartbeats, and events tied to questions.

Revision ID: 0008
Revises: 0007
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: Union[str, Sequence[str], None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SESSION_COLUMNS = [
    sa.Column("proctoring_mode", sa.String(length=16), nullable=True),
    sa.Column("proctoring_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("proctoring_healthy_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("proctoring_coverage", sa.Float(), nullable=True),
    sa.Column("proctoring_stats", sa.JSON(), nullable=True),
]
_EVENT_COLUMNS = [
    sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("turn_number", sa.Integer(), nullable=True),
]


def _add_missing(table: str, columns: list) -> None:
    # Databases adopted from create_all() may already have some of these.
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    missing = [c for c in columns if c.name not in existing]
    if missing:
        with op.batch_alter_table(table) as batch:
            for column in missing:
                batch.add_column(column)


def upgrade() -> None:
    # Existing subjects keep today's behaviour (advisory); required mode is opt-in per subject.
    _add_missing(
        "subjects",
        [sa.Column("proctoring_mode", sa.String(length=16), nullable=False, server_default="advisory")],
    )
    _add_missing("viva_sessions", _SESSION_COLUMNS)
    _add_missing("proctor_events", _EVENT_COLUMNS)


def downgrade() -> None:
    with op.batch_alter_table("proctor_events") as batch:
        for column in reversed(_EVENT_COLUMNS):
            batch.drop_column(column.name)
    with op.batch_alter_table("viva_sessions") as batch:
        for column in reversed(_SESSION_COLUMNS):
            batch.drop_column(column.name)
    with op.batch_alter_table("subjects") as batch:
        batch.drop_column("proctoring_mode")
