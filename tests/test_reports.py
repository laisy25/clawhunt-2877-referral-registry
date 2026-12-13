"""报备：未核验外部转介绍人可报备但奖励暂缓；已核验/会员进入结算。"""
from __future__ import annotations

import uuid

from sqlalchemy import func, select

from app.models import ReferralReport
from tests.support import (
    MEMBER_TOKEN,
    SALES_TOKEN,
    STAFF_TOKEN,
    activate_member,
    auth,
    error_code,
    register_external,
)


def _external_report(client, token: str, subject: str = "虚构客户 D（外部报备）"):
    return client.post(
        "/api/ref/referrers/external/reports",
        json={"subject": subject, "note": "行业：虚构制造业"},
        headers={"X-Referrer-Token": token},
    )


def test_member_report_settles(client, session):
    activate_member(client)
    response = client.post(
        "/api/ref/referrers/me/reports",
        json={"subject": "虚构客户 E（会员报备）"},
        headers=auth(MEMBER_TOKEN),
    )
    assert response.status_code == 201, response.text
    report = response.json()["report"]
    assert report["reward_status"] == "accrued"
    assert report["settlement_eligible"] is True
    assert report["rule_version"] == 1
    assert report["status"] == "submitted"
    assert session.scalar(select(func.count()).select_from(ReferralReport)) == 1


def test_unverified_external_can_report_with_deferred_reward(client):
    registration = register_external(client, phone="13600000001")
    token = registration.json()["report_token"]
    response = _external_report(client, token)
    assert response.status_code == 201, response.text
    report = response.json()["report"]
    assert report["reward_status"] == "deferred"
    assert report["settlement_eligible"] is False


def test_verified_external_report_settles(client):
    registration = register_external(client, phone="13600000002")
    token = registration.json()["report_token"]
    referrer_id = registration.json()["referrer"]["referrer_id"]
    verify = client.post(
        f"/api/admin/ref/referrers/{referrer_id}/verify", json={}, headers=auth(STAFF_TOKEN)
    )
    assert verify.status_code == 200
    response = _external_report(client, token)
    assert response.status_code == 201
    assert response.json()["report"]["reward_status"] == "accrued"
    assert response.json()["report"]["settlement_eligible"] is True


def test_inactive_referrer_cannot_report(client, session):
    from app.models import Referrer

    activate_member(client)
    referrer = session.execute(select(Referrer)).scalar_one()
    referrer.status = "suspended"
    session.commit()
    response = client.post(
        "/api/ref/referrers/me/reports",
        json={"subject": "虚构客户 F"},
        headers=auth(MEMBER_TOKEN),
    )
    assert response.status_code == 403
    assert error_code(response) == "REFERRER_INACTIVE"
    assert session.scalar(select(func.count()).select_from(ReferralReport)) == 0


def test_report_requires_subject(client):
    activate_member(client)
    response = client.post(
        "/api/ref/referrers/me/reports",
        json={"subject": "   "},
        headers=auth(MEMBER_TOKEN),
    )
    assert response.status_code == 422
    assert error_code(response) == "INVALID_SUBJECT"


def test_external_report_without_token_unauthorized(client):
    response = client.post("/api/ref/referrers/external/reports", json={"subject": "虚构客户 G"})
    assert response.status_code == 401
    assert error_code(response) == "REFERRER_TOKEN_REQUIRED"


def test_external_report_with_bad_token_unauthorized(client):
    response = client.post(
        "/api/ref/referrers/external/reports",
        json={"subject": "虚构客户 H"},
        headers={"X-Referrer-Token": "not-a-real-token"},
    )
    assert response.status_code == 401
    assert error_code(response) == "INVALID_REFERRER_TOKEN"


def test_report_note_too_long_rejected(client):
    activate_member(client)
    response = client.post(
        "/api/ref/referrers/me/reports",
        json={"subject": "虚构客户 I", "note": "x" * 501},
        headers=auth(MEMBER_TOKEN),
    )
    assert response.status_code == 422


def test_settlement_list_excludes_unverified(client):
    """「不进入结算」不是口头承诺：结算候选取数口里查不到未核验的报备。"""
    activate_member(client)
    member_report = client.post(
        "/api/ref/referrers/me/reports",
        json={"subject": "虚构客户 K（会员报备）"},
        headers=auth(MEMBER_TOKEN),
    )
    assert member_report.status_code == 201
    registration = register_external(client, phone="13600000010")
    token = registration.json()["report_token"]
    referrer_id = registration.json()["referrer"]["referrer_id"]
    assert _external_report(client, token, subject="虚构客户 J").status_code == 201

    before = client.get("/api/admin/ref/settlement/eligible", headers=auth(STAFF_TOKEN))
    assert before.status_code == 200
    assert before.json()["total"] == 1  # 只有会员那条报备

    verify = client.post(
        f"/api/admin/ref/referrers/{referrer_id}/verify", json={}, headers=auth(STAFF_TOKEN)
    )
    assert verify.status_code == 200
    # 核验只影响之后的报备：先前那条 deferred 是快照，不会追溯改成可结算
    assert client.get("/api/admin/ref/settlement/eligible", headers=auth(STAFF_TOKEN)).json()["total"] == 1
    assert _external_report(client, token, subject="虚构客户 L（核验后）").status_code == 201
    after = client.get("/api/admin/ref/settlement/eligible", headers=auth(STAFF_TOKEN))
    assert after.json()["total"] == 2
    assert all(item["settlement_eligible"] for item in after.json()["items"])


def test_settlement_list_forbidden_for_sales(client):
    response = client.get("/api/admin/ref/settlement/eligible", headers=auth(SALES_TOKEN))
    assert response.status_code == 403
    assert error_code(response) == "ROLE_NOT_ALLOWED"


def test_rotate_token_invalidates_old_token(client):
    registration = register_external(client, phone="13600000020")
    old_token = registration.json()["report_token"]
    referrer_id = registration.json()["referrer"]["referrer_id"]
    assert _external_report(client, old_token, subject="虚构客户 M").status_code == 201

    rotated = client.post(
        f"/api/admin/ref/referrers/{referrer_id}/rotate-token", headers=auth(STAFF_TOKEN)
    )
    assert rotated.status_code == 200, rotated.text
    new_token = rotated.json()["report_token"]
    assert new_token != old_token

    stale = _external_report(client, old_token, subject="虚构客户 N")
    assert stale.status_code == 401
    assert error_code(stale) == "INVALID_REFERRER_TOKEN"
    assert _external_report(client, new_token, subject="虚构客户 O").status_code == 201


def test_rotate_token_rejects_member_account(client):
    activate_member(client)
    referrer_id = client.get("/api/ref/referrers/me", headers=auth(MEMBER_TOKEN)).json()["referrer"]["referrer_id"]
    response = client.post(
        f"/api/admin/ref/referrers/{referrer_id}/rotate-token", headers=auth(MEMBER_TOKEN)
    )
    assert response.status_code == 403
    assert error_code(response) == "ROLE_NOT_ALLOWED"


def test_rotate_token_for_unknown_referrer_404(client):
    response = client.post(
        f"/api/admin/ref/referrers/{uuid.uuid4()}/rotate-token", headers=auth(STAFF_TOKEN)
    )
    assert response.status_code == 404
    assert error_code(response) == "REFERRER_NOT_FOUND"
