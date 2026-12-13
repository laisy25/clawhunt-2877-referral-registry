"""短信验证码通道：本单先用境内服务商接口桩，不向境外发任何数据。

生产替换点：实现 ``SmsGateway`` 的 ``send``，接入阿里云短信 / 腾讯云短信
的国内节点（``dysmsapi.aliyuncs.com`` 等）。验证码只在本机内存里保存
TTL 与尝试次数；真实部署应换成 Redis，接口不变。
"""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Protocol

from .errors import ApiError

MAX_ATTEMPTS = 5


@dataclass
class SendResult:
    request_id: str
    expires_in: int


@dataclass
class _CodeEntry:
    code: str
    expires_at: float
    attempts: int = 0


class SmsGateway(Protocol):
    def send(self, phone: str) -> SendResult: ...

    def verify(self, phone: str, code: str) -> None: ...


@dataclass
class StubSmsGateway:
    """进程内桩：验证码 6 位、单次有效、5 次错误即作废。"""

    ttl_seconds: int = 300
    _entries: dict[str, _CodeEntry] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _clock: Callable[[], float] = time.monotonic
    sent: list[tuple[str, str]] = field(default_factory=list)

    def _new_code(self) -> str:
        return f"{secrets.randbelow(10**6):06d}"

    def send(self, phone: str) -> SendResult:
        code = self._new_code()
        now = self._clock()
        with self._lock:
            self._entries[phone] = _CodeEntry(code=code, expires_at=now + self.ttl_seconds)
            self.sent.append((phone, code))
        # 真实通道在这里调用服务商；桩不打印明文验证码，避免日志泄露。
        return SendResult(request_id=f"stub-{secrets.token_hex(8)}", expires_in=self.ttl_seconds)

    def last_code(self, phone: str) -> str | None:
        """仅测试与本地联调用：从桩里取最近一次下发的验证码。"""
        with self._lock:
            entry = self._entries.get(phone)
            return entry.code if entry else None

    def verify(self, phone: str, code: str) -> None:
        now = self._clock()
        with self._lock:
            entry = self._entries.get(phone)
            if entry is None:
                raise ApiError(400, "SMS_CODE_NOT_SENT", "请先获取短信验证码")
            if now > entry.expires_at:
                self._entries.pop(phone, None)
                raise ApiError(400, "SMS_CODE_EXPIRED", "短信验证码已过期，请重新获取")
            if not secrets.compare_digest(entry.code, (code or "").strip()):
                entry.attempts += 1
                if entry.attempts >= MAX_ATTEMPTS:
                    self._entries.pop(phone, None)
                    raise ApiError(400, "SMS_CODE_ATTEMPTS_EXCEEDED", "验证码错误次数过多，请重新获取")
                raise ApiError(400, "SMS_CODE_INVALID", "短信验证码不正确")
            self._entries.pop(phone, None)

    def reset(self) -> None:
        with self._lock:
            self._entries.clear()
            self.sent.clear()
