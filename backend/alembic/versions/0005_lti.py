"""Moodle (LTI 1.3): user and activity links, login state, launches, and gradebook sync on sessions.

Revision ID: 0005
Revises: 0004
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: Union[str, Sequence[str], None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _base_columns() -> list:
    return [
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    # Databases adopted from create_all() (no migration history) may already have these.
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())

    if "lti_user_links" not in tables:
        op.create_table(
            "lti_user_links",
            sa.Column("issuer", sa.String(length=255), nullable=False),
            sa.Column("lti_sub", sa.String(length=255), nullable=False),
            sa.Column("user_id", sa.String(length=36), nullable=False),
            *_base_columns(),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("issuer", "lti_sub", name="uq_lti_user_links_issuer_sub"),
        )
        op.create_index("ix_lti_user_links_id", "lti_user_links", ["id"])
        op.create_index("ix_lti_user_links_user_id", "lti_user_links", ["user_id"])

    if "lti_resource_links" not in tables:
        op.create_table(
            "lti_resource_links",
            sa.Column("issuer", sa.String(length=255), nullable=False),
            sa.Column("deployment_id", sa.String(length=255), nullable=False),
            sa.Column("resource_link_id", sa.String(length=255), nullable=False),
            sa.Column("title", sa.String(length=255), nullable=True),
            sa.Column("context_id", sa.String(length=255), nullable=True),
            sa.Column("context_title", sa.String(length=255), nullable=True),
            sa.Column("subject_id", sa.String(length=36), nullable=True),
            sa.Column("lineitem_url", sa.Text(), nullable=True),
            sa.Column("lineitems_url", sa.Text(), nullable=True),
            sa.Column("ags_scopes", sa.JSON(), nullable=True),
            *_base_columns(),
            sa.ForeignKeyConstraint(["subject_id"], ["subjects.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("issuer", "resource_link_id", name="uq_lti_resource_links_issuer_link"),
        )
        op.create_index("ix_lti_resource_links_id", "lti_resource_links", ["id"])
        op.create_index("ix_lti_resource_links_subject_id", "lti_resource_links", ["subject_id"])

    if "lti_login_states" not in tables:
        op.create_table(
            "lti_login_states",
            sa.Column("state", sa.String(length=64), nullable=False),
            sa.Column("nonce", sa.String(length=64), nullable=False),
            sa.Column("expires_at", sa.Float(), nullable=False),
            sa.Column("used_at", sa.Float(), nullable=True),
            *_base_columns(),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_lti_login_states_id", "lti_login_states", ["id"])
        op.create_index("ix_lti_login_states_state", "lti_login_states", ["state"], unique=True)

    if "lti_launches" not in tables:
        op.create_table(
            "lti_launches",
            sa.Column("user_id", sa.String(length=36), nullable=False),
            sa.Column("kind", sa.String(length=16), nullable=False),
            sa.Column("is_instructor", sa.Boolean(), nullable=False),
            sa.Column("resource_link_id", sa.String(length=36), nullable=True),
            sa.Column("deployment_id", sa.String(length=255), nullable=False),
            sa.Column("context_title", sa.String(length=255), nullable=True),
            sa.Column("deep_link_return_url", sa.Text(), nullable=True),
            sa.Column("deep_link_data", sa.Text(), nullable=True),
            sa.Column("deep_link_settings", sa.JSON(), nullable=True),
            sa.Column("expires_at", sa.Float(), nullable=False),
            *_base_columns(),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["resource_link_id"], ["lti_resource_links.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_lti_launches_id", "lti_launches", ["id"])
        op.create_index("ix_lti_launches_user_id", "lti_launches", ["user_id"])

    columns = {c["name"] for c in inspector.get_columns("viva_sessions")}
    indexes = {i["name"] for i in inspector.get_indexes("viva_sessions")}
    with op.batch_alter_table("viva_sessions", schema=None) as batch_op:
        if "lti_resource_link_id" not in columns:
            batch_op.add_column(sa.Column("lti_resource_link_id", sa.String(length=36), nullable=True))
            batch_op.create_foreign_key(
                "fk_viva_sessions_lti_resource_link_id",
                "lti_resource_links",
                ["lti_resource_link_id"],
                ["id"],
                ondelete="SET NULL",
            )
        if "ix_viva_sessions_lti_resource_link_id" not in indexes:
            batch_op.create_index("ix_viva_sessions_lti_resource_link_id", ["lti_resource_link_id"])
        if "lti_grade_synced_at" not in columns:
            batch_op.add_column(sa.Column("lti_grade_synced_at", sa.DateTime(timezone=True), nullable=True))
        if "lti_grade_error" not in columns:
            batch_op.add_column(sa.Column("lti_grade_error", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("viva_sessions", schema=None) as batch_op:
        batch_op.drop_index("ix_viva_sessions_lti_resource_link_id")
        batch_op.drop_constraint("fk_viva_sessions_lti_resource_link_id", type_="foreignkey")
        batch_op.drop_column("lti_grade_error")
        batch_op.drop_column("lti_grade_synced_at")
        batch_op.drop_column("lti_resource_link_id")
    op.drop_table("lti_launches")
    op.drop_table("lti_login_states")
    op.drop_table("lti_resource_links")
    op.drop_table("lti_user_links")
