"""请求体契约（pydantic v2）。响应体用普通 dict，字段即契约。"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SmsCodeRequest(StrictModel):
    phone: str


class ActivateRequest(StrictModel):
    accepted_rule_version: int = Field(ge=1)
    agree: bool = False


class ReacceptRequest(StrictModel):
    accepted_rule_version: int = Field(ge=1)
    agree: bool = False


class ExternalRegisterRequest(StrictModel):
    name: str = Field(max_length=80)
    phone: str
    sms_code: str = Field(min_length=4, max_length=8)
    id_number: str = Field(max_length=32)
    accepted_rule_version: int = Field(ge=1)
    agree: bool = False


class ReportRequest(StrictModel):
    subject: str = Field(max_length=120)
    note: str | None = Field(default=None, max_length=500)


class VerifyRequest(StrictModel):
    note: str | None = Field(default=None, max_length=200)


class PublishRuleRequest(StrictModel):
    title: str = Field(max_length=120)
    body: str | None = Field(default=None, max_length=2000)
    version: int | None = Field(default=None, ge=1)
