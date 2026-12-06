"""API のエラー(contracts/app-api/openapi.yaml の Error)。message は画面にそのまま出せる日本語。"""
from __future__ import annotations


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, *, fields: list[dict] | None = None,
                 engine_error: dict | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.fields = fields
        self.engine_error = engine_error

    def body(self) -> dict:
        err: dict = {"code": self.code, "message": self.message}
        if self.fields:
            err["fields"] = self.fields
        if self.engine_error is not None:
            err["engine_error"] = self.engine_error
        return {"error": err}


def not_found(what: str) -> ApiError:
    return ApiError(404, "NOT_FOUND", f"{what}が見つかりません")


def conflict(message: str, code: str = "CONFLICT") -> ApiError:
    return ApiError(409, code, message)


def invalid(field: str, message: str) -> ApiError:
    return ApiError(422, "VALIDATION_ERROR", "入力に誤りがあります", fields=[{"field": field, "message": message}])
