"""统一错误契约：{"error": {"code": ..., "message": ..., ...}}。

平台要求「员工账号 403 + STAFF_NOT_ELIGIBLE」「重复手机号 409」
「未重同意 RULE_REACCEPT_REQUIRED」，调用方按 code 分支，不解析中文文案。
"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra or {}

    def to_response(self) -> JSONResponse:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        payload.update(self.extra)
        return JSONResponse(status_code=self.status_code, content={"error": payload})


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _handle_api_error(_: Request, exc: ApiError) -> JSONResponse:  # noqa: ANN001
        return exc.to_response()
