"""入参校验：手机号、姓名、18 位居民身份证号（GB 11643-1999 校验位）。

校验放在服务层而不是 pydantic 字段上，目的是让非法输入返回
``422 + INVALID_PHONE / INVALID_ID_NUMBER`` 这一套统一错误码，
而不是 pydantic 的字段级 detail 结构。
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date

from .errors import ApiError

PHONE_RE = re.compile(r"^1[3-9]\d{9}$")
ID_RE = re.compile(r"^\d{17}[\dXx]$")
_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CHECK_CODES = "10X98765432"


def normalize_phone(raw: str) -> str:
    """归一化后再查重：全角转半角、去空格/连字符/括号、去 +86 / 0086 前缀。

    不做归一化的话，「+86 138-0000-0001」会绕过手机号唯一索引，
    变成同一号码的第二条外部转介绍人。
    """
    value = unicodedata.normalize("NFKC", (raw or "")).strip()
    value = re.sub(r"[\s\-()]", "", value)
    if value.startswith("+86"):
        value = value[3:]
    elif value.startswith("0086"):
        value = value[4:]
    elif value.startswith("86") and len(value) == 13:
        value = value[2:]
    if not PHONE_RE.match(value):
        raise ApiError(422, "INVALID_PHONE", "手机号必须是 11 位境内手机号")
    return value


def normalize_name(raw: str) -> str:
    name = unicodedata.normalize("NFKC", (raw or "")).strip()
    if not 2 <= len(name) <= 40:
        raise ApiError(422, "INVALID_NAME", "姓名长度必须在 2~40 个字符之间")
    if any(ch in name for ch in "<>\"'\\"):
        raise ApiError(422, "INVALID_NAME", "姓名包含非法字符")
    return name


def validate_mainland_id(raw: str) -> str:
    value = unicodedata.normalize("NFKC", (raw or "")).strip().upper()
    if not ID_RE.match(value):
        raise ApiError(422, "INVALID_ID_NUMBER", "证件号必须是 18 位居民身份证号")
    body, check = value[:17], value[17]
    total = sum(int(ch) * weight for ch, weight in zip(body, _ID_WEIGHTS))
    if _ID_CHECK_CODES[total % 11] != check:
        raise ApiError(422, "INVALID_ID_NUMBER", "证件号校验位不正确")
    birth = value[6:14]
    try:
        born = date(int(birth[:4]), int(birth[4:6]), int(birth[6:8]))
    except ValueError as exc:
        raise ApiError(422, "INVALID_ID_NUMBER", "证件号出生日期不合法") from exc
    if born > date.today() or born.year < 1900:
        raise ApiError(422, "INVALID_ID_NUMBER", "证件号出生日期超出合理区间")
    if value[:2] == "00":
        raise ApiError(422, "INVALID_ID_NUMBER", "证件号地区码不合法")
    return value
