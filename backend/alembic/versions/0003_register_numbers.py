"""Register (roll) numbers and the first-login password change flag.

Revision ID: 0003
Revises: 0002
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: Union[str, Sequence[str], None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Databases adopted from create_all() (no migration history) may already have these columns.
    inspector = sa.inspect(op.get_bind())
    columns = {c["name"] for c in inspector.get_columns("users")}
    indexes = {i["name"] for i in inspector.get_indexes("users")}
    with op.batch_alter_table("users", schema=None) as batch_op:
        if "register_number" not in columns:
            batch_op.add_column(sa.Column("register_number", sa.String(length=32), nullable=True))
        if "must_change_password" not in columns:
            batch_op.add_column(
                sa.Column("must_change_password", sa.Boolean(), server_default=sa.false(), nullable=False)
            )
        if "ix_users_register_number" not in indexes:
            batch_op.create_index(batch_op.f("ix_users_register_number"), ["register_number"], unique=True)


def downgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_users_register_number"))
        batch_op.drop_column("must_change_password")
        batch_op.drop_column("register_number")
