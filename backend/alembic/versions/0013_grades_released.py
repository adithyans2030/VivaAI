"""Teacher approval of viva results: when they were released to the student, and by whom.

Vivas finished before approval existed were already visible to their students, so those with a final
report are marked released now (by no one) rather than disappearing from students' dashboards.

Revision ID: 0013
Revises: 0012
"""

from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: Union[str, Sequence[str], None] = "0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Databases adopted from create_all() may already have these columns.
    inspector = sa.inspect(op.get_bind())
    columns = {c["name"] for c in inspector.get_columns("viva_sessions")}
    with op.batch_alter_table("viva_sessions") as batch:
        if "grades_released_at" not in columns:
            batch.add_column(sa.Column("grades_released_at", sa.DateTime(timezone=True), nullable=True))
        if "grades_released_by" not in columns:
            batch.add_column(sa.Column("grades_released_by", sa.String(length=36), nullable=True))
            batch.create_foreign_key(
                "fk_viva_sessions_grades_released_by_users",
                "users",
                ["grades_released_by"],
                ["id"],
                ondelete="SET NULL",
            )

    sessions = sa.table(
        "viva_sessions",
        sa.column("status", sa.String),
        sa.column("final_report", sa.JSON),
        sa.column("grades_released_at", sa.DateTime(timezone=True)),
    )
    op.execute(
        sessions.update()
        .where(
            sessions.c.status == "COMPLETED",
            sessions.c.final_report.is_not(None),
            sessions.c.grades_released_at.is_(None),
        )
        .values(grades_released_at=datetime.now(timezone.utc))
    )


def downgrade() -> None:
    with op.batch_alter_table("viva_sessions") as batch:
        batch.drop_constraint("fk_viva_sessions_grades_released_by_users", type_="foreignkey")
        batch.drop_column("grades_released_by")
        batch.drop_column("grades_released_at")
