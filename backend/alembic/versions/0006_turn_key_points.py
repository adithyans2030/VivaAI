"""Store the examiner's expected key points on each turn, for the grader.

Revision ID: 0006
Revises: 0005
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: Union[str, Sequence[str], None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Databases adopted from create_all() may already have the column.
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("turns")}
    if "expected_key_points" not in columns:
        with op.batch_alter_table("turns") as batch:
            batch.add_column(sa.Column("expected_key_points", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("turns") as batch:
        batch.drop_column("expected_key_points")
