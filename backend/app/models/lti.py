"""Moodle (LTI 1.3) integration state.

- LtiUserLink: which VivaIQ account a Moodle user is (Moodle's stable `sub`, per issuer).
- LtiResourceLink: one Moodle activity, the VivaIQ subject it examines, and its gradebook column.
- LtiLoginState: the single-use state/nonce pair of an OIDC login in progress.
- LtiLaunch: a verified launch handed from the backend to the frontend (start a viva, set up an
  activity, or pick a subject for Moodle's "Select content").

Times in LtiLoginState and LtiLaunch are Unix epoch seconds, like the other auth state tables.
"""

from typing import Any, Dict, List, Optional

from sqlalchemy import JSON, Float, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class LtiUserLink(Base):
    __tablename__ = "lti_user_links"
    __table_args__ = (UniqueConstraint("issuer", "lti_sub", name="uq_lti_user_links_issuer_sub"),)

    issuer: Mapped[str] = mapped_column(String(255), nullable=False)
    lti_sub: Mapped[str] = mapped_column(String(255), nullable=False)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )


class LtiResourceLink(Base):
    __tablename__ = "lti_resource_links"
    __table_args__ = (UniqueConstraint("issuer", "resource_link_id", name="uq_lti_resource_links_issuer_link"),)

    issuer: Mapped[str] = mapped_column(String(255), nullable=False)
    deployment_id: Mapped[str] = mapped_column(String(255), nullable=False)
    resource_link_id: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    context_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    context_title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # None until a teacher picks the subject this activity examines.
    subject_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("subjects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Assignment and Grade Services endpoints from the latest launch.
    lineitem_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    lineitems_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ags_scopes: Mapped[Optional[List[str]]] = mapped_column(JSON, nullable=True)


class LtiLoginState(Base):
    __tablename__ = "lti_login_states"

    state: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    nonce: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[float] = mapped_column(Float, nullable=False)
    used_at: Mapped[Optional[float]] = mapped_column(Float, nullable=True)


class LtiLaunch(Base):
    __tablename__ = "lti_launches"

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # "resource" | "deep_link"
    is_instructor: Mapped[bool] = mapped_column(default=False, nullable=False)
    resource_link_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("lti_resource_links.id", ondelete="CASCADE"), nullable=True
    )
    deployment_id: Mapped[str] = mapped_column(String(255), nullable=False)
    context_title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # Deep linking only: where to send the chosen subject, and Moodle's opaque data to echo back.
    deep_link_return_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    deep_link_data: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    deep_link_settings: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    expires_at: Mapped[float] = mapped_column(Float, nullable=False)
