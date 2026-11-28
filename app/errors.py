"""统一的 API 异常。

所有业务校验失败使用 ApiError，由 main.py 注册的处理器转成
{"detail": "...", "extra": ...} 的 JSON 响应。
"""

from __future__ import annotations

from typing import Any


class ApiError(Exception):
    def __init__(self, status_code: int, detail: str, extra: Any = None):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.extra = extra
