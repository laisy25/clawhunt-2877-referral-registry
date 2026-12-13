"""规则版本发布与 RULE_REACCEPT_REQUIRED 门禁（会员路径与外部路径）。"""
from __future__ import annotations

from sqlalchemy import func, select

from app.models import ReferralReport, RuleAcceptance
from tests.support import (
    ADMIN_TOKEN,
    MEMBER_TOKEN,
    SALES_TOKEN,
    activate_member,
    auth,
    error_code,
    publish_rule,
    register_external,
)


def _report_member(client, subject="虚构客户 A（会员报备）"):
    return client.post(
        "/api/ref/referrers/me/reports",
        json={"subject": subject, "note": "虚构测试数据"},
        headers=auth(MEMBER_TOKEN),
    )


def test_publish_new_rule_version(client):
    response = publish_rule(client)
    assert response.status_code == 201, response.text
    assert response.json()["rule"]["version"] == 2
    current = client.get("/api/ref/reward-rules/current")
    assert current.json()["rule"]["version"] == 2


def test_publish_requires_staff_role(client):
    response = publish_rule(client, token=SALES_TOKEN)
    assert response.status_code == 403
    assert error_code(response) == "ROLE_NOT_ALLOWED"


def test_publish_rejects_skipped_version(client):
    response = client.post(
        "/api/admin/ref/reward-rules",
        json={"title": "跳号版本", "version": 5},
        headers=auth(ADMIN_TOKEN),
    )
    assert response.status_code == 409
    assert error_code(response) == "RULE_VERSION_CONFLICT"


def test_new_version_marks_member_needs_reaccept(client):
    activate_member(client)
    publish_rule(client)
    response = client.get("/api/ref/referrers/me", headers=auth(MEMBER_TOKEN))
    referrer = response.json()["referrer"]
    assert referrer["needs_reaccept"] is True
    assert referrer["accepted_rule_version"] == 1
    assert referrer["current_rule_version"] == 2


def test_report_requires_reaccept_after_new_version(client, session):
    """验收 3：新规则版本发布后，未重新同意的转介绍人报备 → RULE_REACCEPT_REQUIRED。"""
    activate_member(client)
    publish_rule(client)
    response = _report_member(client)
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "RULE_REACCEPT_REQUIRED"
    assert error["current_rule_version"] == 2
    assert error["accepted_rule_version"] == 1
    assert session.scalar(select(func.count()).select_from(ReferralReport)) == 0


def test_member_can_reaccept_and_then_report(client, session):
    activate_member(client)
    publish_rule(client)
    reaccept = client.post(
        "/api/ref/referrers/me/accept-rule",
        json={"accepted_rule_version": 2, "agree": True},
        headers=auth(MEMBER_TOKEN),
    )
    assert reaccept.status_code == 200, reaccept.text
    assert reaccept.json()["referrer"]["needs_reaccept"] is False
    report = _report_member(client)
    assert report.status_code == 201, report.text
    assert report.json()["report"]["reward_status"] == "accrued"
    assert session.scalar(select(func.count()).select_from(RuleAcceptance)) == 2


def test_reaccept_without_agreement_rejected(client):
    activate_member(client)
    publish_rule(client)
    response = client.post(
        "/api/ref/referrers/me/accept-rule",
        json={"accepted_rule_version": 2, "agree": False},
        headers=auth(MEMBER_TOKEN),
    )
    assert response.status_code == 422
    assert error_code(response) == "AGREEMENT_REQUIRED"


def test_external_report_also_gated_by_rule_version(client, session):
    registration = register_external(client, phone="13700000001")
    token = registration.json()["report_token"]
    publish_rule(client)
    blocked = client.post(
        "/api/ref/referrers/external/reports",
        json={"subject": "虚构客户 B（外部报备）"},
        headers={"X-Referrer-Token": token},
    )
    assert blocked.status_code == 409
    assert error_code(blocked) == "RULE_REACCEPT_REQUIRED"
    assert blocked.json()["error"]["reaccept_endpoint"] == "/api/ref/referrers/external/accept-rule"

    reaccept = client.post(
        "/api/ref/referrers/external/accept-rule",
        json={"accepted_rule_version": 2, "agree": True},
        headers={"X-Referrer-Token": token},
    )
    assert reaccept.status_code == 200, reaccept.text
    report = client.post(
        "/api/ref/referrers/external/reports",
        json={"subject": "虚构客户 B（外部报备）"},
        headers={"X-Referrer-Token": token},
    )
    assert report.status_code == 201, report.text
    assert report.json()["report"]["settlement_eligible"] is False
    assert session.scalar(select(func.count()).select_from(ReferralReport)) == 1


def test_report_uses_current_rule_version_snapshot(client, session):
    activate_member(client)
    first = _report_member(client)
    assert first.status_code == 201
    publish_rule(client)
    client.post(
        "/api/ref/referrers/me/accept-rule",
        json={"accepted_rule_version": 2, "agree": True},
        headers=auth(MEMBER_TOKEN),
    )
    second = _report_member(client, subject="虚构客户 C（第二版规则）")
    assert second.status_code == 201
    versions = session.scalars(select(ReferralReport.rule_version).order_by(ReferralReport.created_at)).all()
    assert versions == [1, 2]
