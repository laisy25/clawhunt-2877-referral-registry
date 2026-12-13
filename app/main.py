"""FastAPI 应用装配。启动不读数据库：引擎与配置在首个请求时惰性初始化。"""
from __future__ import annotations

import os

from fastapi import FastAPI

from .api.routes import build_router
from .errors import install_error_handlers
from .sms import StubSmsGateway


def create_app() -> FastAPI:
    app = FastAPI(
        title="会员空间平台 · 转介绍人登记接口",
        version="1.0.0",
        description="会员一键开通、外部个人登记与人工核验、奖励规则版本同意与报备门禁。",
    )
    ttl = int(os.environ.get("REF_SMS_CODE_TTL_SECONDS", "300"))
    app.state.sms = StubSmsGateway(ttl_seconds=ttl)
    install_error_handlers(app)
    app.include_router(build_router())

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
