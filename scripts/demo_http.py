#!/usr/bin/env python
"""真实 HTTP 冒烟：起一个 uvicorn 进程，用 httpx 把三条验收路径各打一遍。

前置：一个已迁移且只放了一版奖励规则的空库。
    set REF_DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:5433/ref2877_demo
    set REF_ID_ENCRYPTION_KEY=... & set REF_ID_FINGERPRINT_KEY=...
    set REF_IAM_STUB_PATH=data/iam_stub.json
    set REF_DEV_ECHO_SMS_CODE=1     # 仅演示：桩通道把验证码带回响应
    python scripts/demo_http.py

输出同时写到 evidence/http-demo.txt（UTF-8 / LF）。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "evidence" / "http-demo.txt"
LINES: list[str] = []

# 本机回环请求必须绕开系统代理：环境里的 ALL_PROXY 会让 httpx 报 Invalid port
CLIENT = httpx.Client(trust_env=False, timeout=20.0)


def _get(url: str, headers: dict | None = None) -> httpx.Response:
    return CLIENT.get(url, headers=headers)


def _post(url: str, **kwargs) -> httpx.Response:
    return CLIENT.post(url, **kwargs)


def log(text: str = "") -> None:
    print(text)
    LINES.append(text)


def _id_checksum(body: str) -> str:
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    total = sum(int(ch) * w for ch, w in zip(body, weights))
    return "10X98765432"[total % 11]


def make_id(seq: str = "061") -> str:
    body = f"11010119900307{seq}"
    return body + _id_checksum(body)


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
    raise RuntimeError(f"服务未在超时内就绪：{last}")


def show(step: str, response: httpx.Response) -> dict:
    try:
        body = response.json()
    except json.JSONDecodeError:
        body = {"raw": response.text[:400]}
    log(f"\n### {step}")
    log(f"HTTP {response.status_code}")
    log(json.dumps(body, ensure_ascii=False, indent=2)[:1800])
    return body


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
        log(f"# HTTP 冒烟记录（uvicorn 真实进程 + httpx 真实请求）\n\n基址：{base}")
        member = {"Authorization": "Bearer tok-member-1001"}
        staff = {"Authorization": "Bearer tok-staff-2001"}
        admin = {"Authorization": "Bearer tok-admin-9001"}

        show(
            "0. 空库首次发布奖励规则 v1（管理员）",
            _post(
                f"{base}/api/admin/ref/reward-rules",
                json={"title": "转介绍奖励规则 v1（演示版）", "body": "虚构演示规则：签约后按合同额 2% 计发。"},
                headers=admin,
            ),
        )
        show("0b. 当前生效规则", _get(f"{base}/api/ref/reward-rules/current"))

        show(
            "1. 验收①：员工账号开通转介绍人 → 403 STAFF_NOT_ELIGIBLE",
            _post(
                f"{base}/api/ref/referrers/me/activate",
                json={"accepted_rule_version": 1, "agree": True},
                headers=staff,
            ),
        )

        show(
            "2. 会员一键开通 → 201，记录 accepted_rule_version=1",
            _post(
                f"{base}/api/ref/referrers/me/activate",
                json={"accepted_rule_version": 1, "agree": True},
                headers=member,
            ),
        )

        phone = f"1370000{int(time.time()) % 10000:04d}"
        code_body = show("3. 发送短信验证码（境内通道桩）", _post(f"{base}/api/ref/sms-codes", json={"phone": phone}))
        sms_code = code_body.get("debug_code") or os.environ.get("DEMO_SMS_CODE", "000000")

        registration = show(
            "4. 外部个人登记 → 201（含一次性报备令牌）",
            _post(
                f"{base}/api/ref/referrers/external",
                json={
                    "name": "虚构外部演示",
                    "phone": phone,
                    "sms_code": sms_code,
                    "id_number": make_id(),
                    "accepted_rule_version": 1,
                    "agree": True,
                },
            ),
        )
        token = (registration.get("referrer") and registration) or {}
        report_token = token.get("report_token", "")
        referrer_id = (token.get("referrer") or {}).get("referrer_id", "")

        second_code = _post(f"{base}/api/ref/sms-codes", json={"phone": phone}).json().get("debug_code", "")
        show(
            "5. 验收②：同一手机号再次登记 → 409 PHONE_ALREADY_REGISTERED",
            _post(
                f"{base}/api/ref/referrers/external",
                json={
                    "name": "虚构外部演示乙",
                    "phone": phone,
                    "sms_code": second_code,
                    "id_number": make_id("062"),
                    "accepted_rule_version": 1,
                    "agree": True,
                },
            ),
        )

        show(
            "6. 未核验先报备 → 201，但 reward_status=deferred、settlement_eligible=false",
            _post(
                f"{base}/api/ref/referrers/external/reports",
                json={"subject": "虚构客户（演示）", "note": "行业：虚构制造业"},
                headers={"X-Referrer-Token": report_token},
            ),
        )

        show(
            "7. 员工人工核验 → 200，real_name_verified=true",
            _post(
                f"{base}/api/admin/ref/referrers/{referrer_id}/verify",
                json={"note": "演示：现场核验虚构证件原件"},
                headers=staff,
            ),
        )

        show(
            "8. 核验后再报备 → 201，reward_status=accrued",
            _post(
                f"{base}/api/ref/referrers/external/reports",
                json={"subject": "虚构客户（演示二）"},
                headers={"X-Referrer-Token": report_token},
            ),
        )

        show(
            "8b. 结算候选报备（只出会员与已核验的外部）",
            _get(f"{base}/api/admin/ref/settlement/eligible", headers=staff),
        )

        show(
            "9. 发布新奖励规则版本 → 201（v2）",
            _post(
                f"{base}/api/admin/ref/reward-rules",
                json={"title": "转介绍奖励规则 v2（演示版）"},
                headers=admin,
            ),
        )

        show(
            "10. 验收③：未重新同意就报备 → 409 RULE_REACCEPT_REQUIRED",
            _post(
                f"{base}/api/ref/referrers/me/reports",
                json={"subject": "虚构客户（演示三）"},
                headers=member,
            ),
        )

        show(
            "11. 重新勾选同意 → 200（随后第 12 步再报备）",
            _post(
                f"{base}/api/ref/referrers/me/accept-rule",
                json={"accepted_rule_version": 2, "agree": True},
                headers=member,
            ),
        )
        show(
            "12. 报备成功 → 201，rule_version=2",
            _post(
                f"{base}/api/ref/referrers/me/reports",
                json={"subject": "虚构客户（演示四）"},
                headers=member,
            ),
        )
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        output = proc.stdout.read() if proc.stdout else ""
        if output:
            log("\n### uvicorn 日志（截尾）")
            log("\n".join(output.splitlines()[-8:]))
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text("\n".join(LINES) + "\n", encoding="utf-8", newline="\n")
        print(f"\n已写入 {OUT}")


if __name__ == "__main__":
    raise SystemExit(main())
