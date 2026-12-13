"""错误契约与健康检查：调用方按 error.code 分支。"""
from __future__ import annotations

from tests.support import MEMBER_TOKEN, STAFF_TOKEN, auth, error_code


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_error_envelope_shape(client):
    response = client.get("/api/ref/referrers/me")
    assert response.status_code == 401
    body = response.json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == "UNAUTHENTICATED"
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]


def test_invalid_token_rejected(client):
    response = client.get("/api/ref/referrers/me", headers=auth("expired-token"))
    assert response.status_code == 401
    assert error_code(response) == "INVALID_TOKEN"


def test_malformed_authorization_header(client):
    response = client.get("/api/ref/referrers/me", headers={"Authorization": "Token abc"})
    assert response.status_code == 401
    assert error_code(response) == "INVALID_AUTHORIZATION"


def test_unknown_route_returns_404(client):
    assert client.get("/api/ref/nope").status_code == 404


def test_extra_fields_rejected(client):
    response = client.post(
        "/api/ref/referrers/me/activate",
        json={"accepted_rule_version": 1, "agree": True, "member_id": "M-HACK"},
        headers=auth(MEMBER_TOKEN),
    )
    assert response.status_code == 422


def test_staff_cannot_query_referrer_status(client):
    response = client.get("/api/ref/referrers/me", headers=auth(STAFF_TOKEN))
    assert response.status_code == 403
    assert error_code(response) == "STAFF_NOT_ELIGIBLE"
