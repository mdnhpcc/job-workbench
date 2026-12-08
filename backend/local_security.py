from __future__ import annotations

import os
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Awaitable, Callable

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response


MAX_JSON_BYTES = 14 * 1024 * 1024
MAX_KEY_BYTES = 8 * 1024
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
DEFAULT_PORT = 8000


def _resolve_port(port: int | None = None) -> int:
    if port is None:
        raw = os.environ.get("JOB_WORKBENCH_PORT", str(DEFAULT_PORT)).strip()
        try:
            resolved = int(raw)
        except ValueError as exc:
            raise ValueError(f"invalid JOB_WORKBENCH_PORT: {raw!r}") from exc
    else:
        if isinstance(port, bool) or not isinstance(port, int):
            raise ValueError(f"invalid port: {port!r}")
        resolved = port
    if not (1 <= resolved <= 65535):
        raise ValueError(f"port out of range (1..65535): {resolved}")
    return resolved


class ApiProblem(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def problem_response(code: str, message: str, status: int) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


@dataclass
class LocalSecurity:
    allowed_hosts: frozenset[str]
    allowed_origins: frozenset[str]
    session_token: str

    @classmethod
    def create(cls, port: int | None = None) -> "LocalSecurity":
        active_port = _resolve_port(port)
        return cls(
            allowed_hosts=frozenset({f"127.0.0.1:{active_port}", "testserver"}),
            allowed_origins=frozenset({f"http://127.0.0.1:{active_port}", "http://127.0.0.1:5173", "http://testserver"}),
            session_token=secrets.token_urlsafe(32),
        )


class LocalSecurityMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, security: LocalSecurity):
        super().__init__(app)
        self.security = security
        self.key_attempts: dict[str, deque[float]] = defaultdict(deque)

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        host = request.headers.get("host", "")
        if host not in self.security.allowed_hosts:
            return problem_response("REQUEST_FORBIDDEN", "请求主机不在本机白名单中。", 403)
        origin = request.headers.get("origin")
        if origin and origin not in self.security.allowed_origins:
            return problem_response("REQUEST_FORBIDDEN", "请求来源不在本机白名单中。", 403)
        if request.method in WRITE_METHODS:
            content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                return problem_response("REQUEST_FORBIDDEN", "写请求必须使用 application/json。", 415)
            if not secrets.compare_digest(request.headers.get("x-session-token", ""), self.security.session_token):
                return problem_response("REQUEST_FORBIDDEN", "会话令牌无效，请刷新页面。", 403)
            body = await request.body()
            limit = MAX_KEY_BYTES if request.url.path == "/api/settings/api-key" else MAX_JSON_BYTES
            if len(body) > limit:
                return problem_response("CAPACITY_EXCEEDED", "请求内容超过允许大小。", 413)
            if request.url.path == "/api/settings/api-key":
                client = request.client.host if request.client else "unknown"
                now, attempts = time.monotonic(), self.key_attempts[client]
                while attempts and now - attempts[0] >= 60:
                    attempts.popleft()
                if len(attempts) >= 10:
                    return problem_response("RATE_LIMITED", "凭据操作过于频繁，请稍后重试。", 429)
                attempts.append(now)
        return await call_next(request)
