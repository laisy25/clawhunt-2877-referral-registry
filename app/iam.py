"""统一身份（S2-IAM）对接点：本单先用桩，接口签名按真实 IAM 预留。

真实 IAM 交回来后，只改 ``HttpIamProvider.resolve``：
校验 JWT 签名 → 取 ``member_id`` / ``display_name`` / ``roles`` / ``org_id``。
角色口径：``member`` 已认证会员；``staff`` 客户员工；``sales`` 招商业务员；
``admin`` 平台管理员。员工与招商业务员账号一律不能开通转介绍人。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any, Protocol

from .errors import ApiError

ROLE_MEMBER = "member"
ROLE_STAFF = "staff"
ROLE_SALES = "sales"
ROLE_ADMIN = "admin"
STAFF_ROLES = frozenset({ROLE_STAFF, ROLE_SALES, ROLE_ADMIN})


@dataclass(frozen=True)
class Identity:
    account_id: str
    display_name: str
    roles: tuple[str, ...]
    member_id: str | None = None

    @property
    def is_staff_like(self) -> bool:
        return bool(set(self.roles) & STAFF_ROLES)

    @property
    def is_member(self) -> bool:
        return self.member_id is not None and ROLE_MEMBER in self.roles

    def has_any_role(self, roles: set[str] | frozenset[str]) -> bool:
        return bool(set(self.roles) & set(roles))


class IdentityProvider(Protocol):
    def resolve(self, token: str) -> Identity | None: ...


class StubIdentityProvider:
    """读 ``REF_IAM_STUB_PATH``：``{"tokens": {token: {...}}}``，按文件 mtime 热加载。"""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = Lock()
        self._cached_mtime: float | None = None
        self._tokens: dict[str, Identity] = {}

    def _load(self) -> dict[str, Identity]:
        try:
            mtime = self._path.stat().st_mtime
        except FileNotFoundError as exc:
            raise ApiError(503, "IAM_STUB_UNAVAILABLE", "身份桩文件缺失，无法解析登录态") from exc
        with self._lock:
            if self._cached_mtime == mtime:
                return self._tokens
            raw: dict[str, Any] = json.loads(self._path.read_text(encoding="utf-8"))
            tokens: dict[str, Identity] = {}
            for token, item in (raw.get("tokens") or {}).items():
                tokens[token] = Identity(
                    account_id=str(item["account_id"]),
                    display_name=str(item.get("display_name", "")),
                    roles=tuple(str(r) for r in item.get("roles", [])),
                    member_id=item.get("member_id"),
                )
            self._tokens = tokens
            self._cached_mtime = mtime
            return tokens

    def resolve(self, token: str) -> Identity | None:
        return self._load().get(token)
