"""HTTP 路由：只做协议转换与状态码，业务判断在 services。"""
from __future__ import annotations

import os
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Response

from ..deps import (
    ActorDep,
    OptionalActorDep,
    ReferrerTokenDep,
    SessionDep,
    get_sms,
)
from ..schemas import (
    ActivateRequest,
    ExternalRegisterRequest,
    PublishRuleRequest,
    ReacceptRequest,
    ReportRequest,
    SmsCodeRequest,
    VerifyRequest,
)
from ..services import referrers as svc

ref_router = APIRouter(prefix="/ref")
admin_router = APIRouter(prefix="/admin/ref")

SmsDep = Depends(get_sms)


@ref_router.post("/sms-codes", status_code=202)
def send_sms_code(payload: SmsCodeRequest, sms=SmsDep) -> dict[str, Any]:
    from ..validators import normalize_phone

    phone = normalize_phone(payload.phone)
    result = sms.send(phone)
    body: dict[str, Any] = {
        "request_id": result.request_id,
        "expires_in": result.expires_in,
        "channel": "domestic_sms_stub",
    }
    # 仅本地联调/演示可用：桩通道不真正发短信，需要把验证码带回去；
    # 生产环境不得设置该变量，验证码只经短信下发。
    if os.environ.get("REF_DEV_ECHO_SMS_CODE", "").lower() in {"1", "true", "yes"}:
        body["debug_code"] = getattr(sms, "last_code", lambda _: None)(phone)
    return body


@ref_router.get("/reward-rules/current")
def get_current_rule(session: SessionDep) -> dict[str, Any]:
    return {"rule": svc.public_rule_payload(svc.current_rule(session))}


@ref_router.post("/referrers/me/activate", status_code=201)
def activate_referrer(
    payload: ActivateRequest,
    session: SessionDep,
    actor: ActorDep,
    response: Response,
) -> dict[str, Any]:
    referrer, created = svc.activate_member(
        session,
        identity=actor,
        accepted_rule_version=payload.accepted_rule_version,
        agree=payload.agree,
    )
    if not created:
        response.status_code = 200
    return {
        "referrer": svc.referrer_payload(referrer, svc.current_rule(session)),
        "created": created,
    }


@ref_router.post("/referrers/me/accept-rule")
def reaccept_rule(
    payload: ReacceptRequest,
    session: SessionDep,
    actor: ActorDep,
) -> dict[str, Any]:
    svc.accept_member_rule(
        session,
        identity=actor,
        accepted_rule_version=payload.accepted_rule_version,
        agree=payload.agree,
    )
    return {"referrer": svc.get_me(session, actor)}


@ref_router.get("/referrers/me")
def get_me(session: SessionDep, actor: ActorDep) -> dict[str, Any]:
    return {"referrer": svc.get_me(session, actor)}


@ref_router.post("/referrers/me/reports", status_code=201)
def create_member_report(
    payload: ReportRequest,
    session: SessionDep,
    actor: ActorDep,
) -> dict[str, Any]:
    report = svc.submit_member_report(
        session, identity=actor, subject=payload.subject, note=payload.note
    )
    return {"report": svc.report_payload(report)}


@ref_router.post("/referrers/external", status_code=201)
def register_external(
    payload: ExternalRegisterRequest,
    session: SessionDep,
    actor: OptionalActorDep,
    sms=SmsDep,
) -> dict[str, Any]:
    referrer, token = svc.register_external(
        session,
        name=payload.name,
        phone=payload.phone,
        sms_code=payload.sms_code,
        id_number=payload.id_number,
        accepted_rule_version=payload.accepted_rule_version,
        agree=payload.agree,
        sms=sms,
        actor_account_id=actor.account_id if actor else None,
    )
    payload_out = svc.referrer_payload(referrer, svc.current_rule(session))
    return {
        "referrer": payload_out,
        "report_token": token,
        "next_step": "等待客户员工在 /api/admin/ref/referrers/{id}/verify 完成实名核验；核验前报备的奖励暂缓",
    }


@ref_router.post("/referrers/external/accept-rule")
def external_reaccept(
    payload: ReacceptRequest,
    session: SessionDep,
    token: ReferrerTokenDep,
) -> dict[str, Any]:
    referrer = svc.accept_external_rule(
        session,
        token=token,
        accepted_rule_version=payload.accepted_rule_version,
        agree=payload.agree,
    )
    return {"referrer": svc.referrer_payload(referrer, svc.current_rule(session))}


@ref_router.post("/referrers/external/reports", status_code=201)
def create_external_report(
    payload: ReportRequest,
    session: SessionDep,
    token: ReferrerTokenDep,
) -> dict[str, Any]:
    report = svc.submit_external_report(
        session, token=token, subject=payload.subject, note=payload.note
    )
    return {"report": svc.report_payload(report)}


@admin_router.post("/referrers/{referrer_id}/verify")
def verify_referrer(
    referrer_id: uuid.UUID,
    payload: VerifyRequest,
    session: SessionDep,
    actor: ActorDep,
) -> dict[str, Any]:
    referrer, changed = svc.verify_external(
        session, referrer_id=referrer_id, actor=actor, note=payload.note
    )
    return {
        "referrer": svc.referrer_payload(referrer, svc.current_rule(session)),
        "changed": changed,
        "already_verified": not changed,
    }


@admin_router.get("/settlement/eligible")
def list_settlement_eligible(session: SessionDep, actor: ActorDep) -> dict[str, Any]:
    reports = svc.settlement_eligible_reports(session, actor=actor)
    return {"items": [svc.report_payload(report) for report in reports], "total": len(reports)}


@admin_router.post("/referrers/{referrer_id}/rotate-token")
def rotate_report_token(
    referrer_id: uuid.UUID,
    session: SessionDep,
    actor: ActorDep,
) -> dict[str, Any]:
    referrer, token = svc.rotate_report_token(session, referrer_id=referrer_id, actor=actor)
    return {
        "referrer_id": str(referrer.id),
        "report_token": token,
        "note": "旧令牌立即失效；新令牌只显示这一次，请转交转介绍人本人",
    }


@admin_router.post("/reward-rules", status_code=201)
def publish_rule(
    payload: PublishRuleRequest,
    session: SessionDep,
    actor: ActorDep,
) -> dict[str, Any]:
    rule = svc.publish_rule(
        session, actor=actor, title=payload.title, body=payload.body, version=payload.version
    )
    return {"rule": svc.public_rule_payload(rule)}


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api")
    router.include_router(ref_router)
    router.include_router(admin_router)
    return router
