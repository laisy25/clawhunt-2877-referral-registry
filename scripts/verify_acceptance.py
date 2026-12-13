#!/usr/bin/env python
"""验收自检：只走 HTTP，逐条打三条验收，不 import app 内部函数。

与 tests/ 的区别：tests 用 TestClient 直连 ASGI 并复用仓库夹具；本脚本起真实
uvicorn 进程、用 httpx 发真实请求，按验收原文的顺序手工走一遍，任何一条不符
即非 0 退出。写入 evidence/acceptance.txt（UTF-8 / LF）。

可在同一个库上重复运行：脚本先 GET 当前奖励规则版本，再发布「当前版本 + 1」，
外部登记用每次随机的手机号，所以不依赖库原本是空的（早先的版本直接假定库里
是 v1 / 手机号未登记，第二次跑会得到 8 条假失败）。

前置（与 scripts/demo_http.py 相同）：
    set REF_DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:5432/ref2877_demo
    set REF_ID_ENCRYPTION_KEY=... & set REF_ID_FINGERPRINT_KEY=...
    set REF_IAM_STUB_PATH=data/iam_stub.json
    set REF_DEV_ECHO_SMS_CODE=1        # 仅本地：桩通道把验证码带回响应
    python -m alembic upgrade head
    python scripts/verify_acceptance.py

已知边界：脚本用 REF_DEV_ECHO_SMS_CODE 取验证码（外部没有别的途径拿到桩验证码）；
生产不开该变量时，验证码只经短信下发。
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "evidence" / "acceptance.txt"
LINES: list[str] = []
FAILURES: list[str] = []

# 本机回环：绕开环境里的代理变量
CLIENT = httpx.Client(trust_env=False, timeout=20.0)

MEMBER = {"Authorization": "Bearer tok-member-1001"}
STAFF = {"Authorization": "Bearer tok-staff-2001"}
SALES = {"Authorization": "Bearer tok-sales-3001"}
ADMIN = {"Authorization": "Bearer tok-admin-9001"}


def log(text: str = "") -> None:
    print(text)
    LINES.append(text)


def _id_checksum(body: str) -> str:
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    total = sum(int(ch) * w for ch, w in zip(body, weights))
    return "10X98765432"[total % 11]


def make_id(seq: str = "081") -> str:
    body = f"11010119900307{seq}"
    return body + _id_checksum(body)


def unique_phone() -> str:
    """每次运行一个新号码：判重用例要的是「同一号码第二次」，不要求号码固定。"""
    return "137" + "".join(secrets.choice("0123456789") for _ in range(8))


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_ready(base: str, timeout: float = 40.0) -> None:
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            if CLIENT.get(f"{base}/healthz", timeout=1.5).status_code == 200:
                return
        except httpx.HTTPError as exc:
            last = str(exc)
        time.sleep(0.3)
    raise RuntimeError(f"服务未就绪：{last}")


def check(step: str, ok: bool, detail: str) -> None:
    mark = "PASS" if ok else "FAIL"
    log(f"[{mark}] {step} :: {detail}")
    if not ok:
        FAILURES.append(f"{step}: {detail}")


def body_of(response: httpx.Response) -> dict:
    try:
        return response.json()
    except json.JSONDecodeError:
        return {"raw": response.text[:300]}


def error_code(response: httpx.Response) -> str:
    return (body_of(response).get("error") or {}).get("code", "<no error.code>")


def sms_code(base: str, phone: str) -> str:
    response = CLIENT.post(f"{base}/api/ref/sms-codes", json={"phone": phone})
    if response.status_code != 202:
        raise RuntimeError(f"发送验证码失败：{response.status_code} {response.text[:200]}")
    code = body_of(response).get("debug_code")
    if not code:
        raise RuntimeError("未拿到 debug_code：确认已设置 REF_DEV_ECHO_SMS_CODE=1")
    return code


def current_version(base: str) -> int | None:
    response = CLIENT.get(f"{base}/api/ref/reward-rules/current")
    if response.status_code != 200:
        raise RuntimeError(f"读取当前规则版本失败：{response.status_code} {response.text[:200]}")
    return (body_of(response).get("rule") or {}).get("version")


def publish_rule(base: str, title: str) -> httpx.Response:
    return CLIENT.post(f"{base}/api/admin/ref/reward-rules", json={"title": title}, headers=ADMIN)


def external_body(base: str, phone: str, *, version: int, code: str | None = None,
                  name: str = "虚构外部甲") -> dict:
    return {
        "name": name,
        "phone": phone,
        "sms_code": code if code is not None else sms_code(base, phone),
        "id_number": make_id(),
        "accepted_rule_version": version,
        "agree": True,
    }


def main() -> int:
    if not os.environ.get("REF_DATABASE_URL"):
        print("需要 REF_DATABASE_URL / REF_ID_ENCRYPTION_KEY / REF_IAM_STUB_PATH", file=sys.stderr)
        return 2
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        wait_ready(base)
        log("# 验收自检记录（真实 uvicorn 进程 + httpx 真实 HTTP，不 import app 内部）")
        log(f"\n基址：{base}\n")

        # 0) 前置：发布下一个版本（不假定库里是空的，因此可在同一库重复运行）
        existing = current_version(base)
        v1 = (existing or 0) + 1
        created = publish_rule(base, f"转介绍奖励规则 v{v1}（验收自检）")
        rule = body_of(created).get("rule") or {}
        check("0. 发布奖励规则版本", created.status_code == 201 and rule.get("version") == v1,
              f"HTTP {created.status_code}, version={rule.get('version')}（运行前当前版本={existing}）")

        # 验收 1：员工账号调用开通接口 → 403 STAFF_NOT_ELIGIBLE
        staff_activate = CLIENT.post(
            f"{base}/api/ref/referrers/me/activate",
            json={"accepted_rule_version": v1, "agree": True},
            headers=STAFF,
        )
        check(
            "验收 1 员工账号开通转介绍人",
            staff_activate.status_code == 403 and error_code(staff_activate) == "STAFF_NOT_ELIGIBLE",
            f"HTTP {staff_activate.status_code}, error.code={error_code(staff_activate)}",
        )
        # 1b) 员工漏传 agree 也必须 403：验收结论不能取决于请求体
        staff_no_agree = CLIENT.post(
            f"{base}/api/ref/referrers/me/activate",
            json={"accepted_rule_version": v1},
            headers=STAFF,
        )
        check(
            "验收 1 补充：员工漏传 agree 仍 403（角色判定先于请求体）",
            staff_no_agree.status_code == 403
            and error_code(staff_no_agree) == "STAFF_NOT_ELIGIBLE",
            f"HTTP {staff_no_agree.status_code}, error.code={error_code(staff_no_agree)}",
        )
        sales_activate = CLIENT.post(
            f"{base}/api/ref/referrers/me/activate",
            json={"accepted_rule_version": v1, "agree": True},
            headers=SALES,
        )
        check(
            "补充 招商业务员账号同样被拒",
            sales_activate.status_code == 403 and error_code(sales_activate) == "STAFF_NOT_ELIGIBLE",
            f"HTTP {sales_activate.status_code}, error.code={error_code(sales_activate)}",
        )

        # 会员正常开通（后续验收要用；首次 201，重复 200 幂等）
        member_activate = CLIENT.post(
            f"{base}/api/ref/referrers/me/activate",
            json={"accepted_rule_version": v1, "agree": True},
            headers=MEMBER,
        )
        member_payload = body_of(member_activate).get("referrer") or {}
        check(
            "补充 已认证会员开通成功并记录同意版本",
            member_activate.status_code in (200, 201)
            and member_payload.get("accepted_rule_version") == v1
            and bool(member_payload.get("accepted_at")),
            f"HTTP {member_activate.status_code}, "
            f"accepted_rule_version={member_payload.get('accepted_rule_version')}, "
            f"accepted_at={member_payload.get('accepted_at')}",
        )

        # 验收 2：同一手机号第二次登记 → 409 PHONE_ALREADY_REGISTERED
        phone = unique_phone()
        first_body = external_body(base, phone, version=v1)
        first = CLIENT.post(f"{base}/api/ref/referrers/external", json=first_body)
        check("验收 2 首次登记外部转介绍人", first.status_code == 201,
              f"HTTP {first.status_code}, report_token={'有' if body_of(first).get('report_token') else '无'}")

        # 2a) 原样重放（同一个已消费的验证码）
        replay = CLIENT.post(f"{base}/api/ref/referrers/external", json=first_body)
        check(
            "验收 2 原样重放同一手机号",
            replay.status_code == 409 and error_code(replay) == "PHONE_ALREADY_REGISTERED",
            f"HTTP {replay.status_code}, error.code={error_code(replay)}",
        )
        # 2b) 换一个新验证码再登记
        retry = CLIENT.post(
            f"{base}/api/ref/referrers/external",
            json=external_body(base, phone, version=v1, name="虚构外部乙"),
        )
        check(
            "验收 2 持新验证码再登记同一手机号",
            retry.status_code == 409 and error_code(retry) == "PHONE_ALREADY_REGISTERED",
            f"HTTP {retry.status_code}, error.code={error_code(retry)}",
        )
        # 2c) 换一种写法（+86 / 连字符）仍判重
        variant = CLIENT.post(
            f"{base}/api/ref/referrers/external",
            json=external_body(base, f"+86 {phone[:3]}-{phone[3:7]}-{phone[7:]}", version=v1,
                               name="虚构外部丙"),
        )
        check(
            f"验收 2 手机号换写法（+86 {phone[:3]}-{phone[3:7]}-{phone[7:]}）仍判重",
            variant.status_code == 409 and error_code(variant) == "PHONE_ALREADY_REGISTERED",
            f"HTTP {variant.status_code}, error.code={error_code(variant)}",
        )

        # 验收 3：发布新规则版本后，未重新同意就报备 → RULE_REACCEPT_REQUIRED
        v2 = v1 + 1
        published2 = publish_rule(base, f"转介绍奖励规则 v{v2}（验收自检）")
        check("验收 3 前置：发布新版本奖励规则", published2.status_code == 201,
              f"HTTP {published2.status_code}, version={(body_of(published2).get('rule') or {}).get('version')}")

        me = CLIENT.get(f"{base}/api/ref/referrers/me", headers=MEMBER)
        me_payload = body_of(me).get("referrer") or {}
        check(
            "验收 3 补充：GET /me 报出需要重新同意",
            me.status_code == 200 and me_payload.get("needs_reaccept") is True,
            f"HTTP {me.status_code}, needs_reaccept={me_payload.get('needs_reaccept')}, "
            f"accepted={me_payload.get('accepted_rule_version')}, current={me_payload.get('current_rule_version')}",
        )

        blocked = CLIENT.post(
            f"{base}/api/ref/referrers/me/reports",
            json={"subject": "虚构客户（验收自检）"},
            headers=MEMBER,
        )
        check(
            "验收 3 会员未重新同意即报备",
            blocked.status_code == 409 and error_code(blocked) == "RULE_REACCEPT_REQUIRED",
            f"HTTP {blocked.status_code}, error.code={error_code(blocked)}",
        )

        reaccept = CLIENT.post(
            f"{base}/api/ref/referrers/me/accept-rule",
            json={"accepted_rule_version": v2, "agree": True},
            headers=MEMBER,
        )
        after = body_of(reaccept).get("referrer") or {}
        check(
            "验收 3 补充：重新同意后 needs_reaccept=false",
            reaccept.status_code == 200 and after.get("needs_reaccept") is False,
            f"HTTP {reaccept.status_code}, needs_reaccept={after.get('needs_reaccept')}",
        )
        allowed = CLIENT.post(
            f"{base}/api/ref/referrers/me/reports",
            json={"subject": "虚构客户（重新同意后）"},
            headers=MEMBER,
        )
        report_payload = body_of(allowed).get("report") or {}
        check(
            "验收 3 补充：重新同意后报备放行",
            allowed.status_code == 201 and report_payload.get("rule_version") == v2,
            f"HTTP {allowed.status_code}, rule_version={report_payload.get('rule_version')}",
        )

        total = len(LINES)
        failed = len(FAILURES)
        log("")
        log(f"==== 汇总：{total - 2 - failed} PASS / {failed} FAIL ====")
        for item in FAILURES:
            log(f"  FAIL {item}")
        return 0 if failed == 0 else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        output = proc.stdout.read() if proc.stdout else ""
        if output:
            log("\n### uvicorn 日志（截尾）")
            log("\n".join(output.splitlines()[-6:]))
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text("\n".join(LINES) + "\n", encoding="utf-8", newline="\n")
        print(f"\n已写入 {OUT}")


if __name__ == "__main__":
    raise SystemExit(main())
