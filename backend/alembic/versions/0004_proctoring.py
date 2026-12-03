"""Proctoring: per-session events from the student's browser, and the session's advisory summary.

Revision ID: 0004
Revises: 0003
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: Union[str, Sequence[str], None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Databases adopted from create_all() (no migration history) may already have these.
    inspector = sa.inspect(op.get_bind())
    if "proctor_events" not in inspector.get_table_names():
        op.create_table(
            "proctor_events",
            sa.Column("session_id", sa.String(length=36), nullable=False),
            sa.Column("kind", sa.String(length=32), nullable=False),
            sa.Column("severity", sa.String(length=8), nullable=False),
            sa.Column("offset_ms", sa.Integer(), nullable=False),
            sa.Column("duration_ms", sa.Integer(), nullable=True),
            sa.Column("detail", sa.JSON(), nullable=True),
            sa.Column("snapshot_path", sa.String(length=255), nullable=True),
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["session_id"], ["viva_sessions.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        with op.batch_alter_table("proctor_events", schema=None) as batch_op:
            batch_op.create_index(batch_op.f("ix_proctor_events_id"), ["id"], unique=False)
            batch_op.create_index(batch_op.f("ix_proctor_events_session_id"), ["session_id"], unique=False)

    columns = {c["name"] for c in inspector.get_columns("viva_sessions")}
    with op.batch_alter_table("viva_sessions", schema=None) as batch_op:
        if "proctoring_started_at" not in columns:
            batch_op.add_column(sa.Column("proctoring_started_at", sa.DateTime(timezone=True), nullable=True))
        if "proctoring_concern" not in columns:
            batch_op.add_column(sa.Column("proctoring_concern", sa.String(length=8), nullable=True))
        if "proctoring_reasons" not in columns:
            batch_op.add_column(sa.Column("proctoring_reasons", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("viva_sessions", schema=None) as batch_op:
        batch_op.drop_column("proctoring_reasons")
        batch_op.drop_column("proctoring_concern")
        batch_op.drop_column("proctoring_started_at")
    with op.batch_alter_table("proctor_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_proctor_events_session_id"))
        batch_op.drop_index(batch_op.f("ix_proctor_events_id"))
    op.drop_table("proctor_events")
