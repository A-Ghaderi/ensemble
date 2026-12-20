"""Errors raised by the API client, importable without loading the HTTP stack (hooks' fast paths)."""

from __future__ import annotations


class ApiError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail


class Unreachable(ApiError):
    def __init__(self, detail: str) -> None:
        super().__init__(0, detail)
