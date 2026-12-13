"""会员一键开通：员工拦截、规则版本同意、幂等、登记状态查询。"""
from __future__ import annotations

from sqlalchemy import func, select

from app.models import Referrer, RuleAcceptance
from tests.support import (
    MEMBER2_TOKEN,
    MEMBER_TOKEN,
    NO_MEMBER_TOKEN,
    SALES_TOKEN,
    STAFF_TOKEN,
    activate_member,
    auth,
    error_code,
)


def test_member_activate_creates_referrer(client, session):
    response = activate_member(client)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["created"] is True
    referrer = body["referrer"]
    assert referrer["kind"] == "member"
    assert referrer["real_name_verified"] is True
    assert referrer["accepted_rule_version"] == 1
    assert referrer["needs_reaccept"] is False
    assert referrer["settlement_eligible"] is True
    assert session.scalar(select(func.count()).select_from(Referrer)) == 1

    # 同意落库要能复核：版本 + 时间都写进库，且时间带时区
    row = session.execute(select(Referrer)).scalar_one()
    assert row.accepted_rule_version == 1
    assert row.accepted_at is not None
    assert row.accepted_at.tzinfo is not None
    acceptance = session.execute(select(RuleAcceptance)).scalar_one()
    assert acceptance.rule_version == 1
    assert acceptance.source == "activate"
    assert acceptance.accepted_at is not None


def test_staff_activate_forbidden_with_code(client):
    """验收 1：员工账号 403 + STAFF_NOT_ELIGIBLE。"""
    response = activate_member(client, token=STAFF_TOKEN)
    assert response.status_code == 403
    assert error_code(response) == "STAFF_NOT_ELIGIBLE"


def test_sales_activate_forbidden_with_code(client):
    """验收 1 的补充：招商业务员同属不可开通角色。"""
    response = activate_member(client, token=SALES_TOKEN)
    assert response.status_code == 403
    assert error_code(response) == "STAFF_NOT_ELIGIBLE"


def test_staff_activate_without_agreement_still_403(client):
    """验收 1 只看角色：员工漏传 agree / agree=false 也必须是 403，不能被 422 抢先。

    否则验收结论会取决于请求体（是否带 agree），而不是身份 —— 这是不该有的耦合。
    （agree 为非布尔值是请求体格式错误，由框架在进入处理函数前返回 422，与此无关。）
    """
    for payload in (
        {"accepted_rule_version": 1, "agree": False},
        {"accepted_rule_version": 1},
    ):
        response = client.post(
            "/api/ref/referrers/me/activate", json=payload, headers=auth(STAFF_TOKEN)
        )
        assert response.status_code == 403, response.text
        assert error_code(response) == "STAFF_NOT_ELIGIBLE"


def test_member_activate_requires_login(client):
    response = client.post(
        "/api/ref/referrers/me/activate", json={"accepted_rule_version": 1, "agree": True}
    )
    assert response.status_code == 401
    assert error_code(response) == "UNAUTHENTICATED"


def test_activate_without_member_identity_forbidden(client):
    response = activate_member(client, token=NO_MEMBER_TOKEN)
    assert response.status_code == 403
    assert error_code(response) == "MEMBER_REQUIRED"


def test_activate_requires_rule_agreement(client):
    response = client.post(
        "/api/ref/referrers/me/activate",
        json={"accepted_rule_version": 1, "agree": False},
        headers=auth(MEMBER_TOKEN),
    )
    assert response.status_code == 422
    assert error_code(response) == "AGREEMENT_REQUIRED"


def test_activate_rejects_stale_rule_version(client):
    response = activate_member(client, version=99)
    assert response.status_code == 409
    body = response.json()["error"]
    assert body["code"] == "RULE_VERSION_MISMATCH"
    assert body["current_rule_version"] == 1


def test_activate_is_idempotent(client, session):
    first = activate_member(client)
    second = activate_member(client)
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["created"] is False
    assert second.json()["referrer"]["referrer_id"] == first.json()["referrer"]["referrer_id"]
    assert session.scalar(select(func.count()).select_from(Referrer)) == 1
    assert session.scalar(select(func.count()).select_from(RuleAcceptance)) == 2


def test_two_members_get_separate_referrers(client):
    first = activate_member(client, token=MEMBER_TOKEN)
    second = activate_member(client, token=MEMBER2_TOKEN)
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["referrer"]["referrer_id"] != second.json()["referrer"]["referrer_id"]


def test_get_me_reports_registration_state(client):
    activate_member(client)
    response = client.get("/api/ref/referrers/me", headers=auth(MEMBER_TOKEN))
    assert response.status_code == 200
    referrer = response.json()["referrer"]
    assert referrer["kind"] == "member"
    assert referrer["accepted_rule_version"] == 1
    assert referrer["current_rule_version"] == 1
    assert referrer["needs_reaccept"] is False


def test_get_me_before_activation_returns_404(client):
    response = client.get("/api/ref/referrers/me", headers=auth(MEMBER2_TOKEN))
    assert response.status_code == 404
    assert error_code(response) == "NOT_REGISTERED"


def test_get_me_for_staff_forbidden(client):
    response = client.get("/api/ref/referrers/me", headers=auth(STAFF_TOKEN))
    assert response.status_code == 403
    assert error_code(response) == "STAFF_NOT_ELIGIBLE"


def test_suspended_referrer_cannot_reactivate(client, session):
    activate_member(client)
    referrer = session.execute(select(Referrer)).scalar_one()
    referrer.status = "suspended"
    session.commit()
    response = activate_member(client)
    assert response.status_code == 409
    assert error_code(response) == "REFERRER_INACTIVE"
