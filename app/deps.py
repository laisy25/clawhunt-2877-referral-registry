"""依赖注入：数据库会话、登录态解析、角色判定。

真实 IAM 接回前，``Authorization: Bearer <token>`` 由桩文件解析；
``optional_actor`` 用于公开登记接口（无登录态也能提交，带登录态则记录 created_by）。
"""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_session
from .errors import ApiError
from .iam import Identity, IdentityProvider, StubIdentityProvider

SessionDep = Annotated[Session, Depends(get_session)]

_providers: dict[str, StubIdentityProvider] = {}


def get_identity_provider() -> IdentityProvider:
    path = str(get_settings().iam_stub_path)
    provider = _providers.get(path)
    if provider is None:
        provider = StubIdentityProvider(get_settings().iam_stub_path)
        _providers[path] = provider
    return provider


def _bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise ApiError(401, "INVALID_AUTHORIZATION", "Authorization 头格式应为 Bearer <token>")
    return parts[1].strip()


def current_actor(
    authorization: Annotated[str | None, Header()] = None,
    provider: IdentityProvider = Depends(get_identity_provider),
) -> Identity:
    token = _bearer(authorization)
    if token is None:
        raise ApiError(401, "UNAUTHENTICATED", "缺少登录态")
    identity = provider.resolve(token)
    if identity is None:
        raise ApiError(401, "INVALID_TOKEN", "登录态无效或已过期")
    return identity


def optional_actor(
    authorization: Annotated[str | None, Header()] = None,
    provider: IdentityProvider = Depends(get_identity_provider),
) -> Identity | None:
    token = _bearer(authorization)
    if token is None:
        return None
    return provider.resolve(token)


def get_referrer_token(x_referrer_token: Annotated[str | None, Header()] = None) -> str:
    if not x_referrer_token:
        raise ApiError(401, "REFERRER_TOKEN_REQUIRED", "外部转介绍人需携带 X-Referrer-Token")
    return x_referrer_token


def get_sms(request: Request):
    gateway = getattr(request.app.state, "sms", None)
    if gateway is None:  # pragma: no cover - 装配错误时快速失败
        raise ApiError(503, "SMS_GATEWAY_UNAVAILABLE", "短信通道未装配")
    return gateway


ActorDep = Annotated[Identity, Depends(current_actor)]
OptionalActorDep = Annotated[Identity | None, Depends(optional_actor)]
ReferrerTokenDep = Annotated[str, Depends(get_referrer_token)]
