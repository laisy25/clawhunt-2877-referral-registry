"""转介绍人登记领域逻辑。

三条硬规则都在服务层，路由只做协议转换：
1. 员工 / 招商业务员账号不能开通转介绍人 → 403 STAFF_NOT_ELIGIBLE；
2. 同一手机号只能登记一个外部转介绍人 → 409 PHONE_ALREADY_REGISTERED；
3. 规则发新版后，未重新勾选同意的报备 → 409 RULE_REACCEPT_REQUIRED。
未核验的外部转介绍人仍可报备，但 reward_status=deferred、settlement_eligible=false。

事务边界：写操作在服务函数返回前 ``session.commit()``，而不是依赖 ``get_session``
的 yield 依赖收尾。FastAPI 对 yield 依赖的收尾（commit）发生在响应**发出之后**，
调用方拿到 200 后立刻发下一个请求（换连接/新连接）时可能读到未提交的旧状态 ——
验收 3 的「重新同意 → 立刻报备」就踩得到。这里显式提交，保证读己之写。
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..crypto import (
    decrypt_id_number,
    encrypt_id_number,
    fingerprint_id_number,
    mask_id_number,
    mask_phone,
)
from ..errors import ApiError
from ..iam import ROLE_ADMIN, ROLE_MEMBER, ROLE_STAFF, STAFF_ROLES, Identity
from ..models import ReferralReport, Referrer, RewardRule, RuleAcceptance, VerificationEvent, utcnow
from ..validators import normalize_name, normalize_phone, validate_mainland_id


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _org_id() -> uuid.UUID:
    return get_settings().org_id


def _site_id() -> uuid.UUID:
    return get_settings().site_id


# ---------------------------------------------------------------- 规则版本


def current_rule(session: Session) -> RewardRule | None:
    stmt = (
        select(RewardRule)
        .where(RewardRule.org_id == _org_id(), RewardRule.deleted_at.is_(None), RewardRule.is_published.is_(True))
        .order_by(RewardRule.version.desc())
        .limit(1)
    )
    return session.execute(stmt).scalar_one_or_none()


def require_current_rule(session: Session) -> RewardRule:
    rule = current_rule(session)
    if rule is None:
        raise ApiError(409, "NO_PUBLISHED_RULE", "尚未发布任何奖励规则版本，暂不能开通或报备")
    return rule


def publish_rule(
    session: Session,
    *,
    actor: Identity,
    title: str,
    body: str | None = None,
    version: int | None = None,
) -> RewardRule:
    if not actor.has_any_role({ROLE_STAFF, ROLE_ADMIN}):
        raise ApiError(403, "ROLE_NOT_ALLOWED", "只有客户员工或平台管理员可以发布奖励规则")
    latest = current_rule(session)
    expected = (latest.version if latest else 0) + 1
    if version is not None and version != expected:
        raise ApiError(
            409,
            "RULE_VERSION_CONFLICT",
            f"规则版本必须严格递增，当前应为 {expected}",
            {"expected_version": expected},
        )
    rule = RewardRule(
        org_id=_org_id(),
        site_id=_site_id(),
        version=expected,
        title=title,
        body=body,
        published_at=_now(),
        is_published=True,
        created_by=actor.account_id,
    )
    try:
        with session.begin_nested():
            session.add(rule)
            session.flush()
    except IntegrityError as exc:
        raise ApiError(409, "RULE_VERSION_CONFLICT", "该规则版本已存在") from exc
    session.commit()
    return rule


def public_rule_payload(rule: RewardRule | None) -> dict:
    if rule is None:
        return {"version": None, "title": None, "published_at": None}
    return {
        "version": rule.version,
        "title": rule.title,
        "published_at": rule.published_at.isoformat(),
    }


# ---------------------------------------------------------------- 内部工具


def _record_acceptance(
    session: Session,
    referrer: Referrer,
    *,
    version: int,
    source: str,
    actor_account_id: str | None,
) -> None:
    session.add(
        RuleAcceptance(
            org_id=referrer.org_id,
            site_id=referrer.site_id,
            referrer_id=referrer.id,
            rule_version=version,
            source=source,
            actor_account_id=actor_account_id,
            accepted_at=_now(),
            created_by=actor_account_id,
        )
    )
    referrer.accepted_rule_version = version
    referrer.accepted_at = _now()
    referrer.updated_at = _now()


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _find_member_referrer(session: Session, member_id: str) -> Referrer | None:
    stmt = select(Referrer).where(
        Referrer.org_id == _org_id(),
        Referrer.kind == "member",
        Referrer.member_id == member_id,
        Referrer.deleted_at.is_(None),
    )
    return session.execute(stmt).scalar_one_or_none()


def _find_external_by_phone(session: Session, phone: str) -> Referrer | None:
    stmt = select(Referrer).where(
        Referrer.org_id == _org_id(),
        Referrer.kind == "external",
        Referrer.phone == phone,
        Referrer.deleted_at.is_(None),
    )
    return session.execute(stmt).scalar_one_or_none()


def _require_member_referrer(session: Session, identity: Identity) -> Referrer:
    if identity.is_staff_like:
        raise ApiError(403, "STAFF_NOT_ELIGIBLE", "客户员工与招商业务员账号不能开通转介绍人")
    if not identity.is_member:
        raise ApiError(403, "MEMBER_REQUIRED", "只有已认证会员可以开通转介绍人")
    assert identity.member_id is not None
    referrer = _find_member_referrer(session, identity.member_id)
    if referrer is None:
        raise ApiError(404, "NOT_REGISTERED", "尚未开通转介绍人")
    if referrer.status != "active":
        raise ApiError(403, "REFERRER_INACTIVE", "转介绍人已停用")
    return referrer


def resolve_external_by_token(session: Session, token: str | None) -> Referrer:
    if not token:
        raise ApiError(401, "REFERRER_TOKEN_REQUIRED", "外部转介绍人需携带 X-Referrer-Token")
    stmt = select(Referrer).where(
        Referrer.org_id == _org_id(),
        Referrer.kind == "external",
        Referrer.report_token_hash == _hash_token(token),
        Referrer.deleted_at.is_(None),
    )
    referrer = session.execute(stmt).scalar_one_or_none()
    if referrer is None:
        raise ApiError(401, "INVALID_REFERRER_TOKEN", "报备令牌无效")
    return referrer


def referrer_payload(referrer: Referrer, rule: RewardRule | None) -> dict:
    current_version = rule.version if rule else None
    payload = {
        "referrer_id": str(referrer.id),
        "kind": referrer.kind,
        "status": referrer.status,
        "display_name": referrer.display_name,
        "real_name_verified": referrer.real_name_verified,
        "accepted_rule_version": referrer.accepted_rule_version,
        "accepted_at": referrer.accepted_at.isoformat() if referrer.accepted_at else None,
        "current_rule_version": current_version,
        "needs_reaccept": current_version is not None and referrer.accepted_rule_version != current_version,
        "settlement_eligible": bool(referrer.real_name_verified and referrer.status == "active"),
    }
    if referrer.kind == "external":
        payload["phone_masked"] = mask_phone(referrer.phone or "")
        payload["id_number_masked"] = mask_id_number(referrer.id_number_last4 or "****")
        payload["verified_at"] = referrer.verified_at.isoformat() if referrer.verified_at else None
    return payload


# ---------------------------------------------------------------- 会员开通


def activate_member(
    session: Session,
    *,
    identity: Identity,
    accepted_rule_version: int,
    agree: bool,
) -> tuple[Referrer, bool]:
    """返回 (referrer, created)。重复开通幂等：同一会员只留一行。"""
    # 角色判定先于请求体语义：验收 1 的口径是「员工账号调用开通接口返回 403」，
    # 这个结论不能被 422 AGREEMENT_REQUIRED 抢先 —— 否则调用方漏传 agree 就会得到
    # 一个与角色无关的错误码，验收结论取决于请求体而不是身份。
    if identity.is_staff_like:
        raise ApiError(403, "STAFF_NOT_ELIGIBLE", "客户员工与招商业务员账号不能开通转介绍人")
    if not identity.is_member:
        raise ApiError(403, "MEMBER_REQUIRED", "只有已认证会员可以开通转介绍人")
    if not agree:
        raise ApiError(422, "AGREEMENT_REQUIRED", "必须先勾选同意当前奖励规则")
    rule = require_current_rule(session)
    if accepted_rule_version != rule.version:
        raise ApiError(
            409,
            "RULE_VERSION_MISMATCH",
            f"奖励规则已更新到 v{rule.version}，请拉取最新版本后重新勾选",
            {"current_rule_version": rule.version},
        )
    assert identity.member_id is not None
    existing = _find_member_referrer(session, identity.member_id)
    if existing is not None:
        if existing.status != "active":
            raise ApiError(409, "REFERRER_INACTIVE", "转介绍人已停用，请联系运营")
        existing.display_name = identity.display_name or existing.display_name
        _record_acceptance(
            session, existing, version=rule.version, source="activate", actor_account_id=identity.account_id
        )
        session.flush()
        session.commit()
        return existing, False

    referrer = Referrer(
        org_id=_org_id(),
        site_id=_site_id(),
        kind="member",
        status="active",
        member_id=identity.member_id,
        display_name=identity.display_name or identity.member_id,
        real_name_verified=True,
        verified_at=_now(),
        verified_by="iam",
        accepted_rule_version=rule.version,
        accepted_at=_now(),
        created_by=identity.account_id,
    )
    try:
        with session.begin_nested():
            session.add(referrer)
            session.flush()
    except IntegrityError:
        # 并发开通：另一个请求已插入，按幂等处理
        referrer = _find_member_referrer(session, identity.member_id)
        if referrer is None:
            raise ApiError(409, "REFERRER_CONFLICT", "开通请求冲突，请重试") from None
        _record_acceptance(
            session, referrer, version=rule.version, source="activate", actor_account_id=identity.account_id
        )
        session.flush()
        session.commit()
        return referrer, False
    _record_acceptance(
        session, referrer, version=rule.version, source="activate", actor_account_id=identity.account_id
    )
    session.flush()
    session.commit()
    return referrer, True


def accept_member_rule(session: Session, *, identity: Identity, accepted_rule_version: int, agree: bool) -> Referrer:
    if not agree:
        raise ApiError(422, "AGREEMENT_REQUIRED", "必须先勾选同意当前奖励规则")
    referrer = _require_member_referrer(session, identity)
    rule = require_current_rule(session)
    if accepted_rule_version != rule.version:
        raise ApiError(
            409,
            "RULE_VERSION_MISMATCH",
            f"奖励规则已更新到 v{rule.version}，请拉取最新版本后重新勾选",
            {"current_rule_version": rule.version},
        )
    _record_acceptance(
        session, referrer, version=rule.version, source="reaccept", actor_account_id=identity.account_id
    )
    session.flush()
    session.commit()
    return referrer


def get_me(session: Session, identity: Identity) -> dict:
    referrer = _require_member_referrer(session, identity)
    return referrer_payload(referrer, current_rule(session))


# ---------------------------------------------------------------- 外部登记


def register_external(
    session: Session,
    *,
    name: str,
    phone: str,
    sms_code: str,
    id_number: str,
    accepted_rule_version: int,
    agree: bool,
    sms,
    actor_account_id: str | None,
) -> tuple[Referrer, str]:
    """返回 (referrer, 一次性报备令牌明文)。令牌只存 sha256，服务端不可反查。"""
    clean_name = normalize_name(name)
    clean_phone = normalize_phone(phone)
    clean_id = validate_mainland_id(id_number)
    if not agree:
        raise ApiError(422, "AGREEMENT_REQUIRED", "必须先勾选同意当前奖励规则")
    rule = require_current_rule(session)
    if accepted_rule_version != rule.version:
        raise ApiError(
            409,
            "RULE_VERSION_MISMATCH",
            f"奖励规则已更新到 v{rule.version}，请拉取最新版本后重新勾选",
            {"current_rule_version": rule.version},
        )
    # 查重先于验证码校验：验收口径是「同一手机号第二次登记一律 409」。
    # 若先验码，原样重放（验证码已被首次登记消费）会先撞 400 SMS_CODE_NOT_SENT，
    # 让验收 2 的结果取决于调用方是否重新取码，属于不该有的不确定性。
    # 代价：未持码者可以探测某个号码是否已登记（只能拿到 409 与否，响应里没有任何
    # 已有转介绍人的字段）；缓解方式见 README 第七节「手机号判重与验证码的先后」。
    if _find_external_by_phone(session, clean_phone) is not None:
        raise ApiError(409, "PHONE_ALREADY_REGISTERED", "该手机号已登记外部转介绍人")
    # 新号码仍必须先证明持有该手机号：验证码单次有效、5 次错误作废、TTL 300 秒
    sms.verify(clean_phone, sms_code)

    settings = get_settings()
    token = secrets.token_urlsafe(32)
    referrer = Referrer(
        org_id=_org_id(),
        site_id=_site_id(),
        kind="external",
        status="active",
        display_name=clean_name,
        phone=clean_phone,
        id_number_ciphertext=encrypt_id_number(clean_id, settings.id_encryption_key),
        id_number_last4=clean_id[-4:],
        id_number_fingerprint=fingerprint_id_number(clean_id, settings.id_fingerprint_key),
        real_name_verified=False,
        accepted_rule_version=rule.version,
        accepted_at=_now(),
        report_token_hash=_hash_token(token),
        created_by=actor_account_id,
    )
    try:
        with session.begin_nested():
            session.add(referrer)
            session.flush()
    except IntegrityError as exc:
        raise ApiError(409, "PHONE_ALREADY_REGISTERED", "该手机号已登记外部转介绍人") from exc
    _record_acceptance(
        session, referrer, version=rule.version, source="external_register", actor_account_id=actor_account_id
    )
    session.flush()
    session.commit()
    return referrer, token


def accept_external_rule(session: Session, *, token: str | None, accepted_rule_version: int, agree: bool) -> Referrer:
    if not agree:
        raise ApiError(422, "AGREEMENT_REQUIRED", "必须先勾选同意当前奖励规则")
    referrer = resolve_external_by_token(session, token)
    rule = require_current_rule(session)
    if accepted_rule_version != rule.version:
        raise ApiError(
            409,
            "RULE_VERSION_MISMATCH",
            f"奖励规则已更新到 v{rule.version}，请拉取最新版本后重新勾选",
            {"current_rule_version": rule.version},
        )
    _record_acceptance(
        session, referrer, version=rule.version, source="reaccept", actor_account_id=None
    )
    session.flush()
    session.commit()
    return referrer


# ---------------------------------------------------------------- 人工核验


def verify_external(
    session: Session,
    *,
    referrer_id: uuid.UUID,
    actor: Identity,
    note: str | None = None,
) -> tuple[Referrer, bool]:
    if not actor.has_any_role({ROLE_STAFF, ROLE_ADMIN}):
        raise ApiError(403, "ROLE_NOT_ALLOWED", "只有客户员工或平台管理员可以核验外部转介绍人")
    stmt = select(Referrer).where(
        Referrer.id == referrer_id,
        Referrer.org_id == _org_id(),
        Referrer.deleted_at.is_(None),
    )
    referrer = session.execute(stmt).scalar_one_or_none()
    if referrer is None:
        raise ApiError(404, "REFERRER_NOT_FOUND", "转介绍人不存在")
    if referrer.kind != "external":
        raise ApiError(409, "VERIFY_NOT_APPLICABLE", "会员类转介绍人由统一身份认证，无需人工核验")
    if referrer.real_name_verified:
        return referrer, False
    if referrer.status != "active":
        raise ApiError(409, "REFERRER_INACTIVE", "转介绍人已停用，不能核验")

    referrer.real_name_verified = True
    referrer.verified_at = _now()
    referrer.verified_by = actor.account_id
    referrer.updated_at = _now()
    session.add(
        VerificationEvent(
            org_id=referrer.org_id,
            site_id=referrer.site_id,
            referrer_id=referrer.id,
            action="verified",
            actor_account_id=actor.account_id,
            actor_role=",".join(sorted(set(actor.roles) & {ROLE_STAFF, ROLE_ADMIN})) or "staff",
            note=note,
            created_by=actor.account_id,
        )
    )
    session.flush()
    session.commit()
    return referrer, True


# ---------------------------------------------------------------- 报备


def _check_report_gate(session: Session, referrer: Referrer) -> RewardRule:
    if referrer.status != "active":
        raise ApiError(403, "REFERRER_INACTIVE", "转介绍人已停用，不能报备")
    rule = require_current_rule(session)
    if referrer.accepted_rule_version != rule.version:
        raise ApiError(
            409,
            "RULE_REACCEPT_REQUIRED",
            "奖励规则已发布新版本，报备前必须先重新勾选同意",
            {
                "current_rule_version": rule.version,
                "accepted_rule_version": referrer.accepted_rule_version,
                "reaccept_endpoint": (
                    "/api/ref/referrers/me/accept-rule"
                    if referrer.kind == "member"
                    else "/api/ref/referrers/external/accept-rule"
                ),
            },
        )
    return rule


def _create_report(
    session: Session,
    *,
    referrer: Referrer,
    rule: RewardRule,
    subject: str,
    note: str | None,
    actor_account_id: str | None,
) -> ReferralReport:
    clean_subject = (subject or "").strip()
    if not clean_subject:
        raise ApiError(422, "INVALID_SUBJECT", "报备对象不能为空")
    eligible = bool(referrer.real_name_verified) and referrer.status == "active"
    report = ReferralReport(
        org_id=referrer.org_id,
        site_id=referrer.site_id,
        referrer_id=referrer.id,
        subject=clean_subject,
        note=(note or "").strip() or None,
        status="submitted",
        reward_status="accrued" if eligible else "deferred",
        settlement_eligible=eligible,
        rule_version=rule.version,
        created_by=actor_account_id,
    )
    session.add(report)
    session.flush()
    session.commit()
    return report


def report_payload(report: ReferralReport) -> dict:
    return {
        "report_id": str(report.id),
        "referrer_id": str(report.referrer_id),
        "subject": report.subject,
        "status": report.status,
        "reward_status": report.reward_status,
        "settlement_eligible": report.settlement_eligible,
        "rule_version": report.rule_version,
        "created_at": report.created_at.isoformat() if report.created_at else None,
    }


def submit_member_report(session: Session, *, identity: Identity, subject: str, note: str | None) -> ReferralReport:
    referrer = _require_member_referrer(session, identity)
    rule = _check_report_gate(session, referrer)
    return _create_report(
        session,
        referrer=referrer,
        rule=rule,
        subject=subject,
        note=note,
        actor_account_id=identity.account_id,
    )


def submit_external_report(
    session: Session, *, token: str | None, subject: str, note: str | None
) -> ReferralReport:
    referrer = resolve_external_by_token(session, token)
    rule = _check_report_gate(session, referrer)
    return _create_report(
        session, referrer=referrer, rule=rule, subject=subject, note=note, actor_account_id=None
    )


def decrypt_for_audit(referrer: Referrer) -> str:
    """仅用于核验复核场景（本单不开放接口），证明密文可解。"""
    if referrer.id_number_ciphertext is None:
        raise ValueError("该转介绍人没有证件号密文")
    return decrypt_id_number(referrer.id_number_ciphertext, get_settings().id_encryption_key)


def rotate_report_token(session: Session, *, referrer_id: uuid.UUID, actor: Identity) -> tuple[Referrer, str]:
    """轮换报备令牌：旧令牌立即失效，新令牌只返回这一次（库里仍只存 sha256）。"""
    if not actor.has_any_role({ROLE_STAFF, ROLE_ADMIN}):
        raise ApiError(403, "ROLE_NOT_ALLOWED", "只有客户员工或平台管理员可以轮换报备令牌")
    stmt = select(Referrer).where(
        Referrer.id == referrer_id,
        Referrer.org_id == _org_id(),
        Referrer.deleted_at.is_(None),
    )
    referrer = session.execute(stmt).scalar_one_or_none()
    if referrer is None:
        raise ApiError(404, "REFERRER_NOT_FOUND", "转介绍人不存在")
    if referrer.kind != "external":
        raise ApiError(409, "TOKEN_NOT_APPLICABLE", "会员类转介绍人用登录态报备，没有报备令牌")
    token = secrets.token_urlsafe(32)
    referrer.report_token_hash = _hash_token(token)
    referrer.updated_at = _now()
    session.flush()
    session.commit()
    return referrer, token


def settlement_eligible_reports(session: Session, *, actor: Identity) -> list[ReferralReport]:
    """结算模块的取数口：只出 settlement_eligible=true 的报备，未核验的永远不在里面。"""
    if not actor.has_any_role({ROLE_STAFF, ROLE_ADMIN}):
        raise ApiError(403, "ROLE_NOT_ALLOWED", "只有客户员工或平台管理员可以查看结算候选报备")
    stmt = (
        select(ReferralReport)
        .where(
            ReferralReport.org_id == _org_id(),
            ReferralReport.deleted_at.is_(None),
            ReferralReport.status == "submitted",
            ReferralReport.settlement_eligible.is_(True),
        )
        .order_by(ReferralReport.created_at)
    )
    return list(session.execute(stmt).scalars())
