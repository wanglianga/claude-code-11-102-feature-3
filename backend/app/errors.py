from __future__ import annotations

from typing import Any


class ApiError(Exception):
    def __init__(self, status_code: int, message: str, code: str = "ERROR", **extra: Any) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code
        self.extra = extra


def bad_request(message: str, code: str = "BAD_REQUEST", **extra: Any) -> ApiError:
    return ApiError(400, message, code, **extra)


def forbidden(message: str, code: str = "FORBIDDEN", **extra: Any) -> ApiError:
    return ApiError(403, message, code, **extra)


def not_found(message: str, code: str = "NOT_FOUND", **extra: Any) -> ApiError:
    return ApiError(404, message, code, **extra)


def conflict(message: str, code: str = "CONFLICT", **extra: Any) -> ApiError:
    return ApiError(409, message, code, **extra)


def precondition(message: str, code: str = "PRECONDITION", **extra: Any) -> ApiError:
    return ApiError(412, message, code, **extra)
