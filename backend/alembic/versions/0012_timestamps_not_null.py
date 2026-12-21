"""created_at and updated_at are required on the proctoring and Moodle tables, as on every other table.

Migrations 0004 and 0005 created them nullable, which did not match the models (every row gets both
times when it is written). Rows written outside the app could still hold NULLs, so those are filled in
first: with the other column where it is set, else with the time of this migration.

Revision ID: 0012
Revises: 0011
"""

from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: Union[str, Sequence[str], None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("proctor_events", "lti_launches", "lti_login_states", "lti_resource_links", "lti_user_links")


def _set_null(nullable: bool) -> None:
    for table in TABLES:
        with op.batch_alter_table(table) as batch:
            for column in ("created_at", "updated_at"):
                batch.alter_column(column, existing_type=sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    now = datetime.now(timezone.utc)
    for name in TABLES:
        table = sa.table(
            name,
            sa.column("created_at", sa.DateTime(timezone=True)),
            sa.column("updated_at", sa.DateTime(timezone=True)),
        )
        op.execute(
            table.update()
            .where(table.c.created_at.is_(None))
            .values(created_at=sa.func.coalesce(table.c.updated_at, sa.literal(now, sa.DateTime(timezone=True))))
        )
        op.execute(table.update().where(table.c.updated_at.is_(None)).values(updated_at=table.c.created_at))
    _set_null(False)


def downgrade() -> None:
    _set_null(True)
