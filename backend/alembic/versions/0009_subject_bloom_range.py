"""Teacher-set range of Bloom's levels on each subject.

Revision ID: 0009
Revises: 0008
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: Union[str, Sequence[str], None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Databases adopted from create_all() may already have these columns. Existing subjects get
    # the full range, 1 to 6, so their vivas behave as before.
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("subjects")}
    with op.batch_alter_table("subjects") as batch:
        if "bloom_min" not in columns:
            batch.add_column(sa.Column("bloom_min", sa.Integer(), server_default="1", nullable=False))
        if "bloom_max" not in columns:
            batch.add_column(sa.Column("bloom_max", sa.Integer(), server_default="6", nullable=False))


def downgrade() -> None:
    with op.batch_alter_table("subjects") as batch:
        batch.drop_column("bloom_max")
        batch.drop_column("bloom_min")
