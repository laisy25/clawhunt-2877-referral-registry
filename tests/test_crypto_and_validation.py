"""加密、指纹、证件号校验、配置边界（不依赖数据库）。"""
from __future__ import annotations

import base64

import pytest
from cryptography.exceptions import InvalidTag
from sqlalchemy import create_engine

from app.config import ConfigError, get_settings, reset_settings_cache
from app.crypto import (
    decrypt_id_number,
    encrypt_id_number,
    fingerprint_id_number,
    mask_id_number,
    mask_phone,
)
from app.errors import ApiError
from app.validators import normalize_name, normalize_phone, validate_mainland_id
from tests.support import make_id_number

KEY = base64.urlsafe_b64encode(b"K" * 32).decode()


def _key() -> bytes:
    return base64.urlsafe_b64decode(KEY)


def test_aes_gcm_roundtrip():
    plaintext = make_id_number()
    blob = encrypt_id_number(plaintext, _key())
    assert plaintext.encode() not in blob
    assert decrypt_id_number(blob, _key()) == plaintext


def test_ciphertext_is_randomized():
    plaintext = make_id_number()
    assert encrypt_id_number(plaintext, _key()) != encrypt_id_number(plaintext, _key())


def test_wrong_key_fails_closed():
    blob = encrypt_id_number(make_id_number(), _key())
    with pytest.raises(InvalidTag):
        decrypt_id_number(blob, base64.urlsafe_b64decode(base64.urlsafe_b64encode(b"W" * 32).decode()))


def test_fingerprint_is_stable_and_keyed():
    plaintext = make_id_number()
    assert fingerprint_id_number(plaintext, b"k" * 16) == fingerprint_id_number(plaintext, b"k" * 16)
    assert fingerprint_id_number(plaintext, b"k" * 16) != fingerprint_id_number(plaintext, b"k" * 17)
    assert plaintext not in fingerprint_id_number(plaintext, b"k" * 16)


def test_masks():
    assert mask_phone("13812345678") == "138****5678"
    assert mask_phone("123") == "***"
    assert mask_id_number("1234") == "**************1234"


def test_valid_id_number_passes():
    value = make_id_number()
    assert validate_mainland_id(value.lower()) == value


_VALID_ID = make_id_number()
_WRONG_CHECK = make_id_number()[:-1] + ("0" if make_id_number()[-1] != "0" else "1")


@pytest.mark.parametrize(
    "candidate",
    [
        "11010119900307001",  # 17 位
        _WRONG_CHECK,  # 校验位错
        "110101199013070010",  # 13 月
        "11010118990307001X",  # 1900 年前
    ],
)
def test_invalid_id_numbers_rejected(candidate):
    with pytest.raises(ApiError) as exc:
        validate_mainland_id(candidate)
    assert exc.value.code == "INVALID_ID_NUMBER"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (" 138-0000-0001 ", "13800000001"),
        ("+86 13800000001", "13800000001"),
        ("008613800000001", "13800000001"),
        ("8613800000001", "13800000001"),
        ("１３８０００００００１", "13800000001"),  # 全角数字
    ],
)
def test_phone_normalization(raw, expected):
    assert normalize_phone(raw) == expected


def test_phone_normalization_rejects_out_of_range():
    with pytest.raises(ApiError):
        normalize_phone("12800000001")


def test_name_normalization():
    assert normalize_name(" 虚构 外 部甲 ") == "虚构 外 部甲"
    with pytest.raises(ApiError):
        normalize_name("甲")


def test_settings_require_encryption_key(monkeypatch):
    reset_settings_cache()
    monkeypatch.setenv("REF_DATABASE_URL", "postgresql+psycopg://x/y")
    monkeypatch.delenv("REF_ID_ENCRYPTION_KEY", raising=False)
    try:
        with pytest.raises(ConfigError) as exc:
            get_settings()
        assert "REF_ID_ENCRYPTION_KEY" in str(exc.value)
    finally:
        reset_settings_cache()


def test_settings_reject_short_key(monkeypatch):
    reset_settings_cache()
    monkeypatch.setenv("REF_DATABASE_URL", "postgresql+psycopg://x/y")
    monkeypatch.setenv("REF_ID_ENCRYPTION_KEY", base64.urlsafe_b64encode(b"short").decode())
    try:
        with pytest.raises(ConfigError):
            get_settings()
    finally:
        reset_settings_cache()


def test_postgres_connection_available():
    """证据用：确认跑测试的确实是 PostgreSQL 16。"""
    dsn = get_settings().database_url
    engine = create_engine(dsn)
    with engine.connect() as conn:
        version = conn.exec_driver_sql("select version()").scalar_one()
    engine.dispose()
    assert "PostgreSQL 16" in version
