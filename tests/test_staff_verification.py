"""员工人工核验：角色边界、幂等、审计事件。"""
from __future__ import annotations

import uuid

from sqlalchemy import func, select

from app.models import VerificationEvent
from tests.support import (
    ADMIN_TOKEN,
    MEMBER_TOKEN,
    SALES_TOKEN,
    STAFF_TOKEN,
    activate_member,
    auth,
    error_code,
    register_external,
)


def _external_id(response) -> str:
    assert response.status_code == 201, response.text
    return response.json()["referrer"]["referrer_id"]


def test_staff_can_verify_external_referrer(client, session):
    referrer_id = _external_id(register_external(client, phone="13900000001"))
    response = client.post(
        f"/api/admin/ref/referrers/{referrer_id}/verify",
        json={"note": "现场核验证件原件，虚构数据"},
        headers=auth(STAFF_TOKEN),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["changed"] is True
    assert body["referrer"]["real_name_verified"] is True
    assert body["referrer"]["settlement_eligible"] is True
    assert session.scalar(select(func.count()).select_from(VerificationEvent)) == 1
    event = session.execute(select(VerificationEvent)).scalar_one()
    assert event.actor_account_id == "ACC-2001"
    assert event.action == "verified"


def test_repeated_verify_is_idempotent(client, session):
    referrer_id = _external_id(register_external(client, phone="13900000002"))
    first = client.post(
        f"/api/admin/ref/referrers/{referrer_id}/verify", json={}, headers=auth(STAFF_TOKEN)
    )
    second = client.post(
        f"/api/admin/ref/referrers/{referrer_id}/verify", json={}, headers=auth(STAFF_TOKEN)
    )
    assert first.status_code == 200 and second.status_code == 200
    assert second.json()["changed"] is False
    assert second.json()["already_verified"] is True
    assert session.scalar(select(func.count()).select_from(VerificationEvent)) == 1


def test_sales_cannot_verify(client):
    referrer_id = _external_id(register_external(client, phone="13900000003"))
    response = client.post(
        f"/api/admin/ref/referrers/{referrer_id}/verify", json={}, headers=auth(SALES_TOKEN)
    )
    assert response.status_code == 403
    assert error_code(response) == "ROLE_NOT_ALLOWED"


def test_member_cannot_verify(client):
    referrer_id = _external_id(register_external(client, phone="13900000004"))
    response = client.post(
        f"/api/admin/ref/referrers/{referrer_id}/verify", json={}, headers=auth(MEMBER_TOKEN)
    )
    assert response.status_code == 403
    assert error_code(response) == "ROLE_NOT_ALLOWED"


def test_admin_can_verify(client):
    referrer_id = _external_id(register_external(client, phone="13900000005"))
    response = client.post(
        f"/api/admin/ref/referrers/{referrer_id}/verify", json={}, headers=auth(ADMIN_TOKEN)
    )
    assert response.status_code == 200


def test_verify_unknown_referrer_returns_404(client):
    response = client.post(
        f"/api/admin/ref/referrers/{uuid.uuid4()}/verify", json={}, headers=auth(STAFF_TOKEN)
    )
    assert response.status_code == 404
    assert error_code(response) == "REFERRER_NOT_FOUND"


def test_verify_member_referrer_not_applicable(client):
    activate_member(client)
    response = client.get("/api/ref/referrers/me", headers=auth(MEMBER_TOKEN))
    referrer_id = response.json()["referrer"]["referrer_id"]
    result = client.post(
        f"/api/admin/ref/referrers/{referrer_id}/verify", json={}, headers=auth(STAFF_TOKEN)
    )
    assert result.status_code == 409
    assert error_code(result) == "VERIFY_NOT_APPLICABLE"


def test_verify_requires_login(client):
    referrer_id = _external_id(register_external(client, phone="13900000006"))
    response = client.post(f"/api/admin/ref/referrers/{referrer_id}/verify", json={})
    assert response.status_code == 401
    assert error_code(response) == "UNAUTHENTICATED"


def test_verify_rejects_malformed_uuid(client):
    response = client.post(
        "/api/admin/ref/referrers/not-a-uuid/verify", json={}, headers=auth(STAFF_TOKEN)
    )
    assert response.status_code == 422
