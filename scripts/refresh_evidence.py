#!/usr/bin/env python
"""刷新证据：跑全量 pytest 并把输出写进 evidence/tests.txt（UTF-8, LF）。

用法：
    set REF_TEST_DSN=postgresql+psycopg://postgres@127.0.0.1:5432/ref2877_test
    set REF_MIGRATION_DSN=postgresql+psycopg://postgres@127.0.0.1:5432/ref2877_mig
    python scripts/refresh_evidence.py

用 python 写文件而不是 `>` 重定向：Windows 控制台代码页会把中文写成乱码。
"""
from __future__ import annotations

import os
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence" / "tests.txt"


def pg_version() -> str:
    dsn = os.environ.get("REF_TEST_DSN") or ""
    if not dsn:
        return "未设置 REF_TEST_DSN"
    try:
        import psycopg

        with psycopg.connect(dsn.replace("postgresql+psycopg://", "postgresql://")) as conn:
            with conn.cursor() as cur:
                cur.execute("select version()")
                return str(cur.fetchone()[0])
    except Exception as exc:  # noqa: BLE001
        return f"（取版本失败：{exc}）"


def main() -> int:
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    proc = subprocess.run(
        [sys.executable, "-m", "pytest"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    tail_lines = [line for line in stdout.splitlines() if line.strip()]
    summary = tail_lines[-1].strip() if tail_lines else "(无输出)"
    header = [
        "# 测试实跑记录（本文件由 scripts/refresh_evidence.py 生成，UTF-8 / LF）",
        "",
        f"时间：{datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')}",
        f"解释器：{sys.version.splitlines()[0]}",
        f"平台：{platform.platform()}",
        f"PostgreSQL：{pg_version()}",
        f"测试库：{env.get('REF_TEST_DSN', '(未设置)')}",
        f"迁移库：{env.get('REF_MIGRATION_DSN', '(未设置)')}",
        "命令：python -m pytest",
        "",
        "=" * 78,
        "",
    ]
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    parts = ["\n".join(header) + stdout]
    if stderr.strip():
        # stderr（插件弃用告警等）单列，避免它跑到摘要之后、让人误以为末行不是结论
        parts.append("==================== stderr（非断言失败） ====================\n" + stderr)
    parts.append(
        f"==================== 结论 ====================\n"
        f"命令退出码：{proc.returncode}（0 = 全部用例通过）\n"
        f"摘要末行：{summary}\n"
    )
    EVIDENCE.write_text("\n".join(parts), encoding="utf-8", newline="\n")
    print(f"已写入 {EVIDENCE}")
    print(f"退出码 {proc.returncode}｜摘要末行：{summary}")
    return 0 if proc.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
