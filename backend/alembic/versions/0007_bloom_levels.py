"""Bloom's taxonomy level on each turn; school and programme on each subject.

Revision ID: 0007
Revises: 0006
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: Union[str, Sequence[str], None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Databases adopted from create_all() may already have these columns.
    inspector = sa.inspect(op.get_bind())
    turn_columns = {c["name"] for c in inspector.get_columns("turns")}
    if "bloom_level" not in turn_columns:
        with op.batch_alter_table("turns") as batch:
            batch.add_column(sa.Column("bloom_level", sa.Integer(), nullable=True))

    subject_columns = {c["name"] for c in inspector.get_columns("subjects")}
    with op.batch_alter_table("subjects") as batch:
        if "school" not in subject_columns:
            batch.add_column(sa.Column("school", sa.String(length=40), server_default="general", nullable=False))
        if "program" not in subject_columns:
            batch.add_column(sa.Column("program", sa.String(length=255), server_default="", nullable=False))


def downgrade() -> None:
    with op.batch_alter_table("subjects") as batch:
        batch.drop_column("program")
        batch.drop_column("school")
    with op.batch_alter_table("turns") as batch:
        batch.drop_column("bloom_level")
