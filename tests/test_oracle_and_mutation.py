"""可复算性验证：任意输入 + 独立标准答案 + 比对会红的反例。

这一组用例回答的是「凭什么相信那三条验收断言不是自说自话」：

1. 标准答案（oracle）在本文件里**独立重算**，不复用 app.validators 的常量与实现，
   所以被测实现和服务层校验是两个独立来源，一致才算通过；
2. 输入不是写死的样例，而是固定种子随机生成的 300 组证件号与 200 组手机号变体，
   任意输入都能用 oracle 复算出唯一答案（校验位 / 归一化形），逐组比对；
3. 反向证明比对会红：把期望值改一个字（正确校验位换成错的、403 换成 200），
   同一套比对必须抛 AssertionError。没有这条，前两条只能证明「断言写了」，不能证明「断言有效」。
"""
from __future__ import annotations

import random
import unicodedata

import pytest

from app.errors import ApiError
from app.validators import normalize_phone, validate_mainland_id
from tests.support import STAFF_TOKEN, auth

# ---- 独立标准答案（oracle）：不看 app/validators.py 的实现，按 GB 11643 重算 ----

# 用「位置权重表」的另一种写法：权重 = 2^(17-i) mod 11，与常见 7,9,10,5,... 表等价，
# 但本文件自己算出来，避免与被测实现抄同一份常量而一起错。
def _oracle_weights() -> tuple[int, ...]:
    return tuple(pow(2, 17 - i, 11) for i in range(17))


def _oracle_check_code() -> str:
    return "10X98765432"


ORACLE_WEIGHTS = _oracle_weights()
ORACLE_CHECK = _oracle_check_code()


def oracle_check_digit(body17: str) -> str:
    """标准答案：17 位本体 → 唯一校验位。"""
    assert len(body17) == 17 and body17.isdigit()
    total = sum(int(ch) * w for ch, w in zip(body17, ORACLE_WEIGHTS))
    return ORACLE_CHECK[total % 11]


def oracle_canonical_phone(raw: str) -> str:
    """标准答案：任意写法 → 11 位归一化手机号（不做合法性判断）。"""
    value = unicodedata.normalize("NFKC", raw).strip()
    value = "".join(ch for ch in value if ch not in " -()\t\n")
    for prefix, cut in (("+86", 3), ("0086", 4)):
        if value.startswith(prefix):
            value = value[cut:]
            break
    else:
        if value.startswith("86") and len(value) == 13:
            value = value[2:]
    return value


def random_body(rng: random.Random) -> str:
    """任意输入：合法区码 + 合法生日 + 随机顺序码。"""
    area = rng.choice(["110101", "310104", "440305", "510107", "330106"])
    year = rng.randint(1950, 2004)
    month = rng.randint(1, 12)
    day = rng.randint(1, 28)
    seq = f"{rng.randint(1, 999):03d}"
    return f"{area}{year:04d}{month:02d}{day:02d}{seq}"


def phone_variants(canonical: str, rng: random.Random) -> list[str]:
    """同一号码的任意写法：用来证明归一化不是只认一种拼写。"""
    variants = [
        canonical,
        f"+86{canonical}",
        f"0086{canonical}",
        f"86{canonical}",
        f"+86 {canonical[:3]} {canonical[3:7]} {canonical[7:]}",
        f"{canonical[:3]}-{canonical[3:7]}-{canonical[7:]}",
        f"({canonical[:3]}) {canonical[3:]}",
        "\t".join([canonical[:3], canonical[3:7], canonical[7:]]),
        "".join(chr(ord(ch) + 0xFEE0) for ch in canonical),  # 全角数字
    ]
    rng.shuffle(variants)
    return variants


# ---- ① 任意输入 + 标准答案可复算 ----

def test_id_check_digit_oracle_recomputes_for_arbitrary_inputs():
    rng = random.Random(20260105)
    checked = 0
    for _ in range(300):
        body = random_body(rng)
        expected = oracle_check_digit(body)
        # 标准答案说这个号码合法 → 被测实现必须接受，且原样返回（大写 X 除外）
        assert validate_mainland_id(body + expected) == (body + expected).upper()
        # 标准答案说另外 10 个校验位都错 → 被测实现必须全部拒绝
        for wrong in [c for c in ORACLE_CHECK if c != expected]:
            with pytest.raises(ApiError) as exc:
                validate_mainland_id(body + wrong)
            assert exc.value.code == "INVALID_ID_NUMBER"
            checked += 1
    assert checked == 300 * 10  # 3,000 次反例，不是抽样印象


def test_phone_oracle_matches_service_for_arbitrary_spellings():
    rng = random.Random(20260106)
    for _ in range(200):
        canonical = f"1{rng.choice('3456789')}{rng.randint(0, 999999999):09d}"
        expected = oracle_canonical_phone(canonical)
        assert expected == canonical
        for spelling in phone_variants(canonical, rng):
            assert oracle_canonical_phone(spelling) == canonical
            # 归一化必须幂等：算两遍等于算一遍，否则查重键会在多次调用间漂移
            once = normalize_phone(spelling)
            assert once == canonical
            assert normalize_phone(once) == once


def test_id_oracle_agrees_with_service_on_checksum_only():
    """证明「一致」不是靠两边都放过：本体改成非法出生日期，两边都必须拒绝。"""
    body = "110101" + "19900230" + "001"  # 2 月 30 日
    expected = oracle_check_digit(body)
    with pytest.raises(ApiError) as exc:
        validate_mainland_id(body + expected)
    assert "出生日期" in exc.value.message


# ---- ② 比对会红：把期望值改一个字，同一套比对必须失败 ----

def _compare(actual: int, expected: int, label: str) -> None:
    assert actual == expected, f"{label}: 期望 {expected}，实际 {actual}"


def test_acceptance_comparison_turns_red_when_expectation_mutated(client):
    """验收①的比对器本身要被验证：403 的比对通过，改成 200 必须红。"""
    response = client.post(
        "/api/ref/referrers/me/activate",
        json={"accepted_rule_version": 1, "agree": True},
        headers=auth(STAFF_TOKEN),
    )
    assert response.json()["error"]["code"] == "STAFF_NOT_ELIGIBLE"
    _compare(response.status_code, 403, "员工开通被拒")  # 绿
    with pytest.raises(AssertionError, match="期望 200"):
        _compare(response.status_code, 200, "员工开通被拒")  # 红：证明断言不是恒真


def test_oracle_comparison_turns_red_when_check_digit_mutated():
    """标准答案的比对器同样要被验证：换掉一个校验位必须红。"""
    body = "11010119900307001"
    good = body + oracle_check_digit(body)
    bad = body + ("0" if oracle_check_digit(body) != "0" else "1")
    assert oracle_check_digit(good[:17]) == good[17]
    assert oracle_check_digit(bad[:17]) != bad[17]
    with pytest.raises(ApiError):
        validate_mainland_id(bad)
