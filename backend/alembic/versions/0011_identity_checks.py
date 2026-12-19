"""Voice and photo checks: a per-subject switch, and each viva's agreement and results.

Revision ID: 0011
Revises: 0010
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: Union[str, Sequence[str], None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(table: str) -> set:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    # Databases adopted from create_all() may already have these. Off for every existing subject:
    # comparing voices and faces is processing biometric data, so a teacher has to choose it.
    if "identity_checks" not in _columns("subjects"):
        with op.batch_alter_table("subjects") as batch:
            batch.add_column(sa.Column("identity_checks", sa.Boolean(), server_default=sa.false(), nullable=False))
    if "identity_checks" not in _columns("viva_sessions"):
        with op.batch_alter_table("viva_sessions") as batch:
            batch.add_column(sa.Column("identity_checks", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("viva_sessions") as batch:
        batch.drop_column("identity_checks")
    with op.batch_alter_table("subjects") as batch:
        batch.drop_column("identity_checks")
