"""测试夹具：真实 PostgreSQL 16 + FastAPI TestClient（不含 Docker / 云资源）。

需要的环境变量：
    REF_TEST_DSN        测试库连接串（必填）
    REF_MIGRATION_DSN   迁移验证库（可选，缺省跳过迁移用例）
其余配置（加密密钥、指纹密钥、IAM 桩路径）由本文件注入，密钥为测试专用值。
"""
from __future__ import annotations

import base64
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

from tests.support import IAM_TOKENS  # noqa: E402

TEST_DSN = os.environ.get("REF_TEST_DSN", "").strip()
MIG_DSN = os.environ.get("REF_MIGRATION_DSN", "").strip()
IAM_STUB = ROOT / "tests" / "_iam_stub.json"

os.environ.setdefault("REF_ID_ENCRYPTION_KEY", base64.urlsafe_b64encode(b"T" * 32).decode())
os.environ.setdefault("REF_ID_FINGERPRINT_KEY", "test-fingerprint-key-0123456789")
os.environ["REF_IAM_STUB_PATH"] = str(IAM_STUB)
os.environ.setdefault("REF_SMS_CODE_TTL_SECONDS", "300")
# 演示用的「验证码回显」开关必须对测试不可见：否则同一个 shell 里先跑
# scripts/demo_http.py 再跑 pytest，test_sms_code_endpoint_does_not_echo_code 会假失败。
os.environ.pop("REF_DEV_ECHO_SMS_CODE", None)
# 测试库以 REF_TEST_DSN 为准，不被 shell 里遗留的 REF_DATABASE_URL（演示库）带偏
if TEST_DSN:
    os.environ["REF_DATABASE_URL"] = TEST_DSN
if MIG_DSN:
    os.environ["REF_MIGRATION_DSN"] = MIG_DSN

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.config import DEFAULT_ORG_ID, DEFAULT_SITE_ID  # noqa: E402
from app.db import get_session  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base, RewardRule  # noqa: E402


def pytest_configure(config: pytest.Config) -> None:
    if not TEST_DSN:
        pytest.exit(
            "缺少 REF_TEST_DSN，例：postgresql+psycopg://postgres@127.0.0.1:5433/ref2877_test",
            returncode=2,
        )
    IAM_STUB.parent.mkdir(parents=True, exist_ok=True)
    IAM_STUB.write_text(json.dumps({"tokens": IAM_TOKENS}, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.fixture(scope="session")
def engine():
    eng = create_engine(TEST_DSN, pool_pre_ping=True, future=True)
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def clean_db(engine):
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE ref_referrer_verification_events, ref_referral_reports, "
                "ref_referrer_rule_acceptances, ref_referrers, ref_reward_rules RESTART IDENTITY CASCADE"
            )
        )
    with Session(engine) as session:
        session.add(
            RewardRule(
                id=uuid.uuid4(),
                org_id=DEFAULT_ORG_ID,
                site_id=DEFAULT_SITE_ID,
                version=1,
                title="转介绍奖励规则 v1（2026-01）",
                body="测试专用虚构规则：转介绍成功签约后按合同额 2% 计发。",
                published_at=datetime(2026, 1, 5, tzinfo=timezone.utc),
                is_published=True,
            )
        )
        session.commit()


@pytest.fixture
def session(engine):
    with Session(engine, expire_on_commit=False) as sess:
        yield sess


@pytest.fixture
def client(engine):
    def _override():
        sess = Session(engine, expire_on_commit=False)
        try:
            yield sess
            sess.commit()
        except Exception:
            sess.rollback()
            raise
        finally:
            sess.close()

    app.dependency_overrides[get_session] = _override
    with TestClient(app) as test_client:
        test_client.app.state.sms.reset()
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def fast_clock(client):
    """可拨动的桩时钟：验证码过期分支用。"""
    sms = client.app.state.sms
    original = sms._clock
    offsets = {"seconds": 0.0}
    sms._clock = lambda: original() + offsets["seconds"]
    yield offsets
    sms._clock = original
