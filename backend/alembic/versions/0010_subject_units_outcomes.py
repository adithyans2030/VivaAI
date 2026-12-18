"""Syllabus units and course outcomes on each subject; the unit and outcome of each question.

Revision ID: 0010
Revises: 0009
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: Union[str, Sequence[str], None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Databases adopted from create_all() may already have these columns. Existing subjects get
    # no syllabus (NULL), so their vivas behave as before.
    inspector = sa.inspect(op.get_bind())
    subject_columns = {c["name"] for c in inspector.get_columns("subjects")}
    with op.batch_alter_table("subjects") as batch:
        if "course_outcomes" not in subject_columns:
            batch.add_column(sa.Column("course_outcomes", sa.JSON(), nullable=True))
        if "units" not in subject_columns:
            batch.add_column(sa.Column("units", sa.JSON(), nullable=True))

    turn_columns = {c["name"] for c in inspector.get_columns("turns")}
    with op.batch_alter_table("turns") as batch:
        if "unit_number" not in turn_columns:
            batch.add_column(sa.Column("unit_number", sa.Integer(), nullable=True))
        if "course_outcome" not in turn_columns:
            batch.add_column(sa.Column("course_outcome", sa.String(length=10), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("turns") as batch:
        batch.drop_column("course_outcome")
        batch.drop_column("unit_number")
    with op.batch_alter_table("subjects") as batch:
        batch.drop_column("units")
        batch.drop_column("course_outcomes")
