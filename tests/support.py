"""测试常量与工具函数（不导入 app，保证可以被 conftest 在设置环境变量前导入）。"""
from __future__ import annotations

from typing import Any, Protocol

MEMBER_TOKEN = "tok-member-1001"
MEMBER2_TOKEN = "tok-member-1002"
STAFF_TOKEN = "tok-staff-2001"
SALES_TOKEN = "tok-sales-3001"
ADMIN_TOKEN = "tok-admin-9001"
NO_MEMBER_TOKEN = "tok-account-4001"

IAM_TOKENS: dict[str, dict[str, Any]] = {
    MEMBER_TOKEN: {
        "account_id": "ACC-1001",
        "member_id": "M-1001",
        "display_name": "虚拟会员甲",
        "roles": ["member"],
    },
    MEMBER2_TOKEN: {
        "account_id": "ACC-1002",
        "member_id": "M-1002",
        "display_name": "虚拟会员乙",
        "roles": ["member"],
    },
    STAFF_TOKEN: {
        "account_id": "ACC-2001",
        "member_id": None,
        "display_name": "虚拟员工甲",
        "roles": ["staff"],
    },
    SALES_TOKEN: {
        "account_id": "ACC-3001",
        "member_id": None,
        "display_name": "虚拟招商乙",
        "roles": ["sales"],
    },
    ADMIN_TOKEN: {
        "account_id": "ACC-9001",
        "member_id": None,
        "display_name": "虚拟管理员",
        "roles": ["admin"],
    },
    NO_MEMBER_TOKEN: {
        "account_id": "ACC-4001",
        "member_id": None,
        "display_name": "未认证账号",
        "roles": ["member"],
    },
}


class HttpLike(Protocol):
    def post(self, url: str, **kwargs: Any) -> Any: ...

    def get(self, url: str, **kwargs: Any) -> Any: ...


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _id_checksum(body: str) -> str:
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    total = sum(int(ch) * w for ch, w in zip(body, weights))
    return "10X98765432"[total % 11]


def make_id_number(area: str = "110101", birth: str = "19900307", seq: str = "001") -> str:
    body = f"{area}{birth}{seq}"
    return body + _id_checksum(body)


def request_code(client: Any, phone: str) -> str:
    response = client.post("/api/ref/sms-codes", json={"phone": phone})
    assert response.status_code == 202, response.text
    code = client.app.state.sms.last_code(phone)
    assert code, "桩通道没有下发验证码"
    return code


def external_payload(client: Any, phone: str, **overrides: Any) -> dict[str, Any]:
    payload = {
        "name": "虚构外部甲",
        "phone": phone,
        "sms_code": request_code(client, phone),
        "id_number": make_id_number(),
        "accepted_rule_version": 1,
        "agree": True,
    }
    payload.update(overrides)
    return payload


def register_external(client: Any, phone: str = "13800000001", **overrides: Any) -> Any:
    return client.post("/api/ref/referrers/external", json=external_payload(client, phone, **overrides))


def activate_member(client: Any, token: str = MEMBER_TOKEN, version: int = 1) -> Any:
    return client.post(
        "/api/ref/referrers/me/activate",
        json={"accepted_rule_version": version, "agree": True},
        headers=auth(token),
    )


def publish_rule(client: Any, title: str | None = None, token: str = ADMIN_TOKEN) -> Any:
    return client.post(
        "/api/admin/ref/reward-rules",
        json={"title": title or "转介绍奖励规则 v2（2026-04）"},
        headers=auth(token),
    )


def error_code(response: Any) -> str:
    return response.json()["error"]["code"]
