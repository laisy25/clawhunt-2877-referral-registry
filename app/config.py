"""运行期配置：只从环境变量读取，不在代码或镜像里放默认密钥。

S2-IAM 尚未交付，身份解析走 ``REF_IAM_STUB_PATH`` 指向的桩文件；
对接真实 IAM 时只替换 ``app.iam`` 里的 Provider，本文件不变。
"""
from __future__ import annotations

import base64
import os
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


class ConfigError(RuntimeError):
    """配置缺失或格式非法：启动即失败，不静默降级。"""


DEFAULT_ORG_ID = uuid.UUID("6f3a1c62-0c37-4c0e-9d2b-0b7f0d9a1e11")
DEFAULT_SITE_ID = uuid.UUID("6f3a1c62-0c37-4c0e-9d2b-0b7f0d9a1e12")


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"缺少环境变量 {name}")
    return value


def _decode_key(name: str, raw: str) -> bytes:
    try:
        key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except Exception as exc:  # noqa: BLE001
        raise ConfigError(f"{name} 不是合法的 base64url 字符串") from exc
    if len(key) != 32:
        raise ConfigError(f"{name} 必须解码为 32 字节（AES-256），当前 {len(key)} 字节")
    return key


@dataclass(frozen=True)
class Settings:
    database_url: str
    id_encryption_key: bytes
    id_fingerprint_key: bytes
    iam_stub_path: Path
    org_id: uuid.UUID
    site_id: uuid.UUID
    sms_code_ttl_seconds: int
    sql_echo: bool


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    database_url = _required("REF_DATABASE_URL")
    encryption_key = _decode_key("REF_ID_ENCRYPTION_KEY", _required("REF_ID_ENCRYPTION_KEY"))
    fingerprint_key = _required("REF_ID_FINGERPRINT_KEY").encode("utf-8")
    if len(fingerprint_key) < 16:
        raise ConfigError("REF_ID_FINGERPRINT_KEY 至少 16 字节")
    iam_path = Path(os.environ.get("REF_IAM_STUB_PATH", "data/iam_stub.json")).resolve()
    try:
        org_id = uuid.UUID(os.environ.get("REF_ORG_ID", str(DEFAULT_ORG_ID)))
        site_id = uuid.UUID(os.environ.get("REF_SITE_ID", str(DEFAULT_SITE_ID)))
    except ValueError as exc:
        raise ConfigError("REF_ORG_ID / REF_SITE_ID 必须是 UUID") from exc
    try:
        ttl = int(os.environ.get("REF_SMS_CODE_TTL_SECONDS", "300"))
    except ValueError as exc:
        raise ConfigError("REF_SMS_CODE_TTL_SECONDS 必须是整数") from exc
    if not 60 <= ttl <= 900:
        raise ConfigError("REF_SMS_CODE_TTL_SECONDS 必须在 60~900 秒之间")
    return Settings(
        database_url=database_url,
        id_encryption_key=encryption_key,
        id_fingerprint_key=fingerprint_key,
        iam_stub_path=iam_path,
        org_id=org_id,
        site_id=site_id,
        sms_code_ttl_seconds=ttl,
        sql_echo=os.environ.get("REF_SQL_ECHO", "").lower() in {"1", "true", "yes"},
    )


def reset_settings_cache() -> None:
    get_settings.cache_clear()
