"""外部个人登记：短信验证码、证件号加密存储、手机号唯一 409。"""
from __future__ import annotations

import time

import pytest
from sqlalchemy import func, select

from app.errors import ApiError
from app.models import Referrer
from app.services.referrers import decrypt_for_audit
from tests.support import (
    error_code,
    external_payload,
    make_id_number,
    register_external,
    request_code,
)


def test_external_registration_creates_unverified_referrer(client):
    response = register_external(client, phone="13800000001")
    assert response.status_code == 201, response.text
    body = response.json()
    referrer = body["referrer"]
    assert referrer["kind"] == "external"
    assert referrer["real_name_verified"] is False
    assert referrer["settlement_eligible"] is False
    assert referrer["accepted_rule_version"] == 1
    assert referrer["phone_masked"] == "138****0001"
    assert referrer["id_number_masked"].endswith(make_id_number()[-4:])
    assert body["report_token"]


def test_duplicate_phone_returns_409(client):
    """验收 2：同一手机号第二次登记外部转介绍人 → 409。"""
    first = register_external(client, phone="13800000002")
    assert first.status_code == 201
    second = register_external(client, phone="13800000002", name="虚构外部乙")
    assert second.status_code == 409
    assert error_code(second) == "PHONE_ALREADY_REGISTERED"


def test_duplicate_phone_keeps_single_row(client, session):
    register_external(client, phone="13800000003")
    register_external(client, phone="13800000003")
    assert session.scalar(select(func.count()).select_from(Referrer)) == 1


def test_phone_formatting_cannot_bypass_uniqueness(client, session):
    """归一化后再查重：+86 前缀 / 空格 / 全角写法不能绕过手机号唯一约束。"""
    first = register_external(client, phone="13800000016")
    assert first.status_code == 201

    def _submit(raw_phone: str, name: str, code: str):
        return client.post(
            "/api/ref/referrers/external",
            json={
                "name": name,
                "phone": raw_phone,
                "sms_code": code,
                "id_number": make_id_number(seq="021"),
                "accepted_rule_version": 1,
                "agree": True,
            },
        )

    second = _submit("+86 138-0000-0016", "虚构外部丙", request_code(client, "13800000016"))
    assert second.status_code == 409
    assert error_code(second) == "PHONE_ALREADY_REGISTERED"

    third = _submit("１３８００００００１６", "虚构外部丁", request_code(client, "13800000016"))
    assert third.status_code == 409
    assert error_code(third) == "PHONE_ALREADY_REGISTERED"
    assert session.scalar(select(func.count()).select_from(Referrer)) == 1


def test_same_id_number_different_phone_allowed_but_flagged(client, session):
    """手机号是登记唯一键；同证件号不同手机号可登记，指纹留痕供人工复核。"""
    register_external(client, phone="13800000004")
    response = register_external(client, phone="13800000005")
    assert response.status_code == 201
    fingerprints = session.scalars(select(Referrer.id_number_fingerprint)).all()
    assert len(fingerprints) == 2
    assert fingerprints[0] == fingerprints[1]


def test_id_number_is_encrypted_at_rest(client, session):
    plaintext = make_id_number(seq="007")
    response = register_external(client, phone="13800000006", id_number=plaintext)
    assert response.status_code == 201
    session.expire_all()
    referrer = session.execute(select(Referrer)).scalar_one()
    assert referrer.id_number_ciphertext is not None
    assert plaintext.encode() not in referrer.id_number_ciphertext
    assert plaintext not in str(referrer.id_number_ciphertext)
    assert decrypt_for_audit(referrer) == plaintext
    assert referrer.id_number_last4 == plaintext[-4:]


def test_invalid_phone_rejected(client):
    response = client.post(
        "/api/ref/referrers/external",
        json={
            "name": "虚构外部甲",
            "phone": "12345",
            "sms_code": "123456",
            "id_number": make_id_number(),
            "accepted_rule_version": 1,
            "agree": True,
        },
    )
    assert response.status_code == 422
    assert error_code(response) == "INVALID_PHONE"


def test_invalid_id_number_checksum_rejected(client):
    bad = make_id_number()[:-1] + ("0" if make_id_number()[-1] != "0" else "1")
    response = register_external(client, phone="13800000007", id_number=bad)
    assert response.status_code == 422
    assert error_code(response) == "INVALID_ID_NUMBER"


def test_wrong_sms_code_rejected(client, session):
    phone = "13800000008"
    payload = external_payload(client, phone, sms_code="000000")
    response = client.post("/api/ref/referrers/external", json=payload)
    assert response.status_code == 400
    assert error_code(response) == "SMS_CODE_INVALID"
    assert session.scalar(select(func.count()).select_from(Referrer)) == 0


def test_sms_code_must_be_requested_first(client):
    payload = {
        "name": "虚构外部甲",
        "phone": "13800000009",
        "sms_code": "123456",
        "id_number": make_id_number(),
        "accepted_rule_version": 1,
        "agree": True,
    }
    response = client.post("/api/ref/referrers/external", json=payload)
    assert response.status_code == 400
    assert error_code(response) == "SMS_CODE_NOT_SENT"


def test_expired_sms_code_rejected(client, fast_clock):
    phone = "13800000010"
    payload = external_payload(client, phone)
    fast_clock["seconds"] = 301.0
    response = client.post("/api/ref/referrers/external", json=payload)
    assert response.status_code == 400
    assert error_code(response) == "SMS_CODE_EXPIRED"


def test_replayed_code_still_returns_duplicate_409(client):
    """原样重放（验证码已被首次登记消费）也必须拿到 409。

    验收 2 的口径是「同一手机号第二次登记返回 409」，这条结果不能取决于调用方
    是否重新取验证码。验证码本身仍是单次有效，见 test_sms_code_single_use_at_gateway。
    """
    phone = "13800000011"
    payload = external_payload(client, phone)
    first = client.post("/api/ref/referrers/external", json=payload)
    assert first.status_code == 201
    replay = client.post("/api/ref/referrers/external", json=payload)
    assert replay.status_code == 409
    assert error_code(replay) == "PHONE_ALREADY_REGISTERED"


def test_sms_code_single_use_at_gateway(client):
    """验证码单次有效在通道层成立，不依赖手机号判重顺序。"""
    gateway = client.app.state.sms
    gateway.reset()
    gateway.send("13800000099")
    code = gateway.last_code("13800000099")
    gateway.verify("13800000099", code)
    with pytest.raises(ApiError) as excinfo:
        gateway.verify("13800000099", code)
    assert excinfo.value.code == "SMS_CODE_NOT_SENT"


def test_duplicate_phone_wins_over_invalid_code(client):
    """判重先于验码：号码已登记时，即使验证码是错的也返回 409（不是 400）。"""
    register_external(client, phone="13800000018")
    payload = external_payload(client, "13800000018", sms_code="000000")
    response = client.post("/api/ref/referrers/external", json=payload)
    assert response.status_code == 409
    assert error_code(response) == "PHONE_ALREADY_REGISTERED"


def test_external_register_requires_rule_agreement(client):
    response = register_external(client, phone="13800000012", agree=False)
    assert response.status_code == 422
    assert error_code(response) == "AGREEMENT_REQUIRED"


def test_external_register_rejects_stale_rule_version(client):
    response = register_external(client, phone="13800000013", accepted_rule_version=7)
    assert response.status_code == 409
    assert error_code(response) == "RULE_VERSION_MISMATCH"


def test_sms_code_endpoint_does_not_echo_code(client):
    phone = "13800000014"
    response = client.post("/api/ref/sms-codes", json={"phone": phone})
    assert response.status_code == 202
    body = response.json()
    code = client.app.state.sms.last_code(phone)
    assert code not in str(body)
    assert body["channel"] == "domestic_sms_stub"


def test_sms_code_endpoint_validates_phone(client):
    response = client.post("/api/ref/sms-codes", json={"phone": "99999999999"})
    assert response.status_code == 422
    assert error_code(response) == "INVALID_PHONE"


def test_expired_code_cleanup_is_observable(client, fast_clock):
    phone = "13800000015"
    request_code(client, phone)
    fast_clock["seconds"] = 400.0
    response = client.post(
        "/api/ref/referrers/external",
        json={
            "name": "虚构外部甲",
            "phone": phone,
            "sms_code": client.app.state.sms.last_code(phone) or "000000",
            "id_number": make_id_number(),
            "accepted_rule_version": 1,
            "agree": True,
        },
    )
    assert response.status_code == 400
    assert error_code(response) == "SMS_CODE_EXPIRED"
    assert client.app.state.sms.last_code(phone) is None
    assert time.monotonic() > 0
