"""转介绍人登记：奖励规则版本、转介绍人、同意记录、报备、核验事件。

Revision ID: 0001_referral_registry
Revises:
Create Date: 2026-12-05
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_referral_registry"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ref_reward_rules",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("site_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("is_published", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("org_id", "version", name="uq_ref_reward_rules_org_version"),
    )
    op.create_index("ix_ref_reward_rules_org_id", "ref_reward_rules", ["org_id"])

    op.create_table(
        "ref_referrers",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("site_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("member_id", sa.String(length=64), nullable=True),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("phone", sa.String(length=11), nullable=True),
        sa.Column("id_number_ciphertext", postgresql.BYTEA(), nullable=True),
        sa.Column("id_number_last4", sa.String(length=4), nullable=True),
        sa.Column("id_number_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("real_name_verified", sa.Boolean(), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_by", sa.String(length=64), nullable=True),
        sa.Column("accepted_rule_version", sa.Integer(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("report_token_hash", sa.String(length=64), nullable=True),
    )
    op.create_index("ix_ref_referrers_org_id", "ref_referrers", ["org_id"])
    op.create_index("ix_ref_referrers_id_number_fingerprint", "ref_referrers", ["id_number_fingerprint"])
    op.create_index("ix_ref_referrers_report_token_hash", "ref_referrers", ["report_token_hash"])
    op.create_index(
        "uq_ref_referrers_member",
        "ref_referrers",
        ["org_id", "member_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'member' AND deleted_at IS NULL"),
    )
    op.create_index(
        "uq_ref_referrers_external_phone",
        "ref_referrers",
        ["org_id", "phone"],
        unique=True,
        postgresql_where=sa.text("kind = 'external' AND deleted_at IS NULL"),
    )

    op.create_table(
        "ref_referrer_rule_acceptances",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("site_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "referrer_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("ref_referrers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("rule_version", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("actor_account_id", sa.String(length=64), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "ix_ref_referrer_rule_acceptances_org_id", "ref_referrer_rule_acceptances", ["org_id"]
    )
    op.create_index(
        "ix_ref_referrer_rule_acceptances_referrer_id", "ref_referrer_rule_acceptances", ["referrer_id"]
    )

    op.create_table(
        "ref_referral_reports",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("site_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "referrer_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("ref_referrers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("subject", sa.String(length=120), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reward_status", sa.String(length=16), nullable=False),
        sa.Column("settlement_eligible", sa.Boolean(), nullable=False),
        sa.Column("rule_version", sa.Integer(), nullable=False),
    )
    op.create_index("ix_ref_referral_reports_org_id", "ref_referral_reports", ["org_id"])
    op.create_index("ix_ref_referral_reports_referrer_id", "ref_referral_reports", ["referrer_id"])

    op.create_table(
        "ref_referrer_verification_events",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("site_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "referrer_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("ref_referrers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("actor_account_id", sa.String(length=64), nullable=False),
        sa.Column("actor_role", sa.String(length=32), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_ref_referrer_verification_events_org_id", "ref_referrer_verification_events", ["org_id"]
    )
    op.create_index(
        "ix_ref_referrer_verification_events_referrer_id",
        "ref_referrer_verification_events",
        ["referrer_id"],
    )


def downgrade() -> None:
    op.drop_table("ref_referrer_verification_events")
    op.drop_table("ref_referral_reports")
    op.drop_table("ref_referrer_rule_acceptances")
    op.drop_table("ref_referrers")
    op.drop_table("ref_reward_rules")
