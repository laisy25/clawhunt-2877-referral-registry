"""数据模型：转介绍人登记、奖励规则版本、同意记录、报备、人工核验事件。

统一约定：每张业务表都有 id(UUID) / org_id / site_id / created_at /
created_by / updated_at / deleted_at（软删除）；金额本单不涉及。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from .config import DEFAULT_ORG_ID, DEFAULT_SITE_ID


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OrgMixin:
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, default=DEFAULT_ORG_ID, index=True
    )
    site_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, default=DEFAULT_SITE_ID
    )
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)


class RewardRule(Base, OrgMixin, TimestampMixin):
    """奖励规则版本：发布即新增一行，历史版本只读。"""

    __tablename__ = "ref_reward_rules"
    __table_args__ = (UniqueConstraint("org_id", "version", name="uq_ref_reward_rules_org_version"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Referrer(Base, OrgMixin, TimestampMixin):
    """转介绍人：会员类（member）与外部个人（external）共用一张表。"""

    __tablename__ = "ref_referrers"
    __table_args__ = (
        Index(
            "uq_ref_referrers_member",
            "org_id",
            "member_id",
            unique=True,
            postgresql_where=text("kind = 'member' AND deleted_at IS NULL"),
            sqlite_where=text("kind = 'member' AND deleted_at IS NULL"),
        ),
        Index(
            "uq_ref_referrers_external_phone",
            "org_id",
            "phone",
            unique=True,
            postgresql_where=text("kind = 'external' AND deleted_at IS NULL"),
            sqlite_where=text("kind = 'external' AND deleted_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    member_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(11), nullable=True)
    id_number_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    id_number_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    id_number_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    real_name_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    accepted_rule_version: Mapped[int] = mapped_column(Integer, nullable=False)
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    report_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)

    acceptances: Mapped[list["RuleAcceptance"]] = relationship(back_populates="referrer")
    reports: Mapped[list["ReferralReport"]] = relationship(back_populates="referrer")


class RuleAcceptance(Base, OrgMixin, TimestampMixin):
    """每次勾选同意都留一行，用于事后证明「他签的是哪一版」。"""

    __tablename__ = "ref_referrer_rule_acceptances"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    referrer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("ref_referrers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_account_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    referrer: Mapped[Referrer] = relationship(back_populates="acceptances")


class ReferralReport(Base, OrgMixin, TimestampMixin):
    """报备：未核验的外部转介绍人也能报备，但 reward_status=deferred 不进结算。"""

    __tablename__ = "ref_referral_reports"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    referrer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("ref_referrers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject: Mapped[str] = mapped_column(String(120), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="submitted")
    reward_status: Mapped[str] = mapped_column(String(16), nullable=False)
    settlement_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False)

    referrer: Mapped[Referrer] = relationship(back_populates="reports")


class VerificationEvent(Base, OrgMixin, TimestampMixin):
    """人工核验事件：谁、什么时候、把哪条外部登记置为已核验。"""

    __tablename__ = "ref_referrer_verification_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    referrer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("ref_referrers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_account_id: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
