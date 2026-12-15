"""OpenAI-compatible JSON model request shared by import, review, and material generation."""

from __future__ import annotations

import inspect
import json
import re
import socket
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener, getproxies

from backend.observability import RuntimeObservability, prompt_fingerprint
from backend.settings.model_config import (
    build_chat_completions_url,
    is_deepseek_official_url,
    validate_model_base_url,
    validate_model_name,
)


BASE_URL = "https://api.deepseek.com"
MODEL = "deepseek-flash"
TIMEOUT_SECONDS = 120
MAX_TOKENS = 24000
VALID_REASONING_EFFORTS = frozenset({"none", "low", "high", "max"})
_CODE_FENCE_RE = re.compile(r"^\s*```(?:[a-zA-Z0-9_-]+)?\s*([\s\S]*?)\s*```\s*$")


def _extract_json_content(raw_content: str) -> str:
    """Return raw_content if valid JSON, or strip a single outer Markdown code fence if its interior is valid JSON."""
    try:
        json.loads(raw_content)
        return raw_content
    except json.JSONDecodeError:
        match = _CODE_FENCE_RE.match(raw_content)
        if match is not None:
            inner = match.group(1).strip()
            if inner:
                json.loads(inner)
                return inner
        raise


class ModelProviderError(RuntimeError):
    def __init__(
        self,
        code: str,
        *,
        stop_batch: bool = False,
        retryable: bool = False,
        error_category: str = "systemic",
        message_content: str | None = None,
        finish_reason: str | None = None,
        http_status: int | None = None,
    ):
        super().__init__(code)
        self.code = code
        self.stop_batch = stop_batch
        self.retryable = retryable
        self.error_category = error_category
        self.message_content = message_content if isinstance(message_content, str) else None
        self.finish_reason = finish_reason
        self.http_status = http_status


def _http_transport(request: Request, timeout: int) -> tuple[int, bytes]:
    """Open model HTTP requests with live OS/env proxy lookup so runtime proxy toggles work without restart."""
    opener = build_opener(ProxyHandler(getproxies()))
    with opener.open(request, timeout=timeout) as response:
        return response.status, response.read()


class DeepSeekJSONProvider:
    def __init__(
        self,
        key_reader: Callable[[], str],
        transport: Callable[[Request, int], tuple[int, bytes]] = _http_transport,
        observability: RuntimeObservability | None = None,
        config_reader: Callable[[], dict[str, Any]] | None = None,
    ):
        self._key_reader = key_reader
        self._transport = transport
        self._observability = observability
        self._config_reader = config_reader
        self._invocation_state = threading.local()

    def last_diagnostics(self) -> dict[str, Any] | None:
        last = getattr(self._invocation_state, "last", None)
        return dict(last) if isinstance(last, dict) else None

    @staticmethod
    def _extract_usage_metrics(payload: Any) -> dict[str, Any]:
        metrics: dict[str, Any] = {}
        if not isinstance(payload, dict):
            return metrics
        if isinstance(payload.get("model"), str):
            metrics["response_model"] = payload["model"]
        usage = payload.get("usage")
        if isinstance(usage, dict):
            for key in (
                "prompt_tokens",
                "prompt_cache_hit_tokens",
                "prompt_cache_miss_tokens",
                "completion_tokens",
                "total_tokens",
                "reasoning_tokens",
            ):
                val = usage.get(key)
                if isinstance(val, int):
                    metrics[key] = val
            if "reasoning_tokens" not in metrics:
                comp_details = usage.get("completion_tokens_details")
                if isinstance(comp_details, dict) and isinstance(comp_details.get("reasoning_tokens"), int):
                    metrics["reasoning_tokens"] = comp_details["reasoning_tokens"]
            if "prompt_cache_hit_tokens" not in metrics:
                prompt_details = usage.get("prompt_tokens_details")
                if isinstance(prompt_details, dict) and isinstance(prompt_details.get("cached_tokens"), int):
                    metrics["prompt_cache_hit_tokens"] = prompt_details["cached_tokens"]
        choices = payload.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            choice = choices[0]
            finish_reason = choice.get("finish_reason")
            if isinstance(finish_reason, str):
                metrics["finish_reason"] = finish_reason
            message = choice.get("message")
            if isinstance(message, dict):
                content = message.get("content")
                if isinstance(content, str):
                    metrics["content_char_count"] = len(content)
                reasoning_content = message.get("reasoning_content")
                if isinstance(reasoning_content, str):
                    metrics["reasoning_char_count"] = len(reasoning_content)
        return metrics

    def invoke(
        self,
        system_prompt: str,
        user_prompt: str,
        correction_prompt: str | None = None,
        *,
        reasoning_effort: str = "low",
        thinking_enabled: bool = True,
        stage: str = "unknown",
        prompt_version: str = "",
        flags: dict[str, Any] | None = None,
        ref_id: str = "",
        attempt: int = 1,
    ) -> str:
        started = time.monotonic()
        effort = str(reasoning_effort or "low").strip().lower()
        if thinking_enabled and effort not in VALID_REASONING_EFFORTS:
            raise ValueError(f"INVALID_REASONING_EFFORT:{effort}")
        effective_effort = effort if thinking_enabled else None
        is_correction = bool(correction_prompt)
        diag: dict[str, Any] = {
            "stage": stage,
            "ref_id": ref_id,
            "prompt_version": prompt_version,
            "prompt_hash": prompt_fingerprint(system_prompt),
            "reasoning_effort": effective_effort,
            "thinking_enabled": bool(thinking_enabled),
            "flags": dict(flags or {}),
            "attempt": int(attempt),
            "is_correction": is_correction,
            "outcome": "error",
        }
        key: str | None = None
        request: Request | None = None
        try:
            try:
                key = self._key_reader()
            except Exception:
                raise ModelProviderError(
                    "MODEL_KEY_UNAVAILABLE",
                    stop_batch=True,
                    retryable=False,
                    error_category="systemic",
                ) from None
            if not key:
                raise ModelProviderError(
                    "MODEL_KEY_UNAVAILABLE",
                    stop_batch=True,
                    retryable=False,
                    error_category="systemic",
                )
            if self._config_reader is not None:
                try:
                    cfg = self._config_reader()
                    if not isinstance(cfg, dict):
                        raise ValueError("INVALID_MODEL_CONFIG")
                    effective_base_url = validate_model_base_url(cfg.get("base_url"))
                    effective_model = validate_model_name(cfg.get("model"))
                except Exception:
                    raise ModelProviderError(
                        "MODEL_INVALID_REQUEST",
                        stop_batch=True,
                        retryable=False,
                        error_category="systemic",
                    ) from None
            else:
                effective_base_url = BASE_URL
                effective_model = MODEL

            is_deepseek = is_deepseek_official_url(effective_base_url)
            messages: list[dict[str, str]] = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
            if correction_prompt:
                messages.append({"role": "user", "content": correction_prompt})
            payload_body: dict[str, Any] = {
                "model": effective_model,
                "messages": messages,
                "response_format": {"type": "json_object"},
                "stream": False,
            }
            if is_deepseek:
                payload_body["max_tokens"] = MAX_TOKENS
                payload_body["thinking"] = {"type": "enabled" if thinking_enabled else "disabled"}
                if thinking_enabled:
                    payload_body["reasoning_effort"] = effort
            body = json.dumps(payload_body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            request = Request(
                build_chat_completions_url(effective_base_url),
                data=body,
                headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                method="POST",
            )
            key = None  # Drop local secret reference immediately once request header is built.
            try:
                status, raw = self._transport(request, TIMEOUT_SECONDS)
            except HTTPError as exc:
                status = exc.code
                raw = b""
            except (TimeoutError, socket.timeout):
                raise ModelProviderError(
                    "MODEL_TIMEOUT",
                    stop_batch=False,
                    retryable=True,
                    error_category="transient",
                ) from None
            except URLError as exc:
                if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                    raise ModelProviderError(
                        "MODEL_TIMEOUT",
                        stop_batch=False,
                        retryable=True,
                        error_category="transient",
                    ) from None
                raise ModelProviderError(
                    "MODEL_CONNECTION_FAILED",
                    stop_batch=False,
                    retryable=True,
                    error_category="transient",
                ) from None
            except OSError:
                raise ModelProviderError(
                    "MODEL_CONNECTION_FAILED",
                    stop_batch=False,
                    retryable=True,
                    error_category="transient",
                ) from None
            except Exception:
                # Fail-Closed: unregistered transport/runtime exceptions stop the batch immediately.
                raise ModelProviderError(
                    "MODEL_UNKNOWN_ERROR",
                    stop_batch=True,
                    retryable=False,
                    error_category="systemic",
                ) from None
            finally:
                request = None
                key = None

            diag["http_status"] = int(status)
            if status in {401, 403}:
                raise ModelProviderError(
                    "MODEL_AUTH_FAILED",
                    stop_batch=True,
                    retryable=False,
                    error_category="systemic",
                    http_status=status,
                )
            if status == 402:
                raise ModelProviderError(
                    "MODEL_BALANCE_INSUFFICIENT",
                    stop_batch=True,
                    retryable=False,
                    error_category="systemic",
                    http_status=status,
                )
            if status == 429:
                raise ModelProviderError(
                    "MODEL_RATE_LIMITED",
                    stop_batch=True,
                    retryable=False,
                    error_category="systemic",
                    http_status=status,
                )
            if status in {400, 422}:
                raise ModelProviderError(
                    "MODEL_INVALID_REQUEST",
                    stop_batch=True,
                    retryable=False,
                    error_category="systemic",
                    http_status=status,
                )
            if 500 <= status < 600:
                raise ModelProviderError(
                    "MODEL_HTTP_FAILED",
                    stop_batch=False,
                    retryable=True,
                    error_category="transient",
                    http_status=status,
                )
            if not 200 <= status < 300:
                # Fail-Closed on unexpected HTTP status codes.
                raise ModelProviderError(
                    "MODEL_HTTP_ERROR",
                    stop_batch=True,
                    retryable=False,
                    error_category="systemic",
                    http_status=status,
                )

            content: str | None = None
            try:
                payload: Any = json.loads(raw)
                diag.update(self._extract_usage_metrics(payload))
                choice = payload["choices"][0]
                finish_reason = choice["finish_reason"]
                diag["finish_reason"] = finish_reason
                if finish_reason == "content_filter":
                    raise ModelProviderError(
                        "MODEL_CONTENT_FILTER",
                        stop_batch=False,
                        retryable=False,
                        error_category="content_filter",
                        finish_reason=finish_reason,
                        http_status=status,
                    )
                if finish_reason == "length":
                    raise ModelProviderError(
                        "MODEL_FINISH_LENGTH",
                        stop_batch=False,
                        retryable=True,
                        error_category="transient",
                        finish_reason=finish_reason,
                        http_status=status,
                    )
                if finish_reason == "insufficient_system_resource":
                    raise ModelProviderError(
                        "MODEL_INSUFFICIENT_RESOURCE",
                        stop_batch=False,
                        retryable=True,
                        error_category="transient",
                        finish_reason=finish_reason,
                        http_status=status,
                    )
                if finish_reason != "stop":
                    raise ModelProviderError(
                        "MODEL_FINISH_NOT_STOP",
                        stop_batch=False,
                        retryable=False,
                        error_category="contract",
                        finish_reason=finish_reason,
                        http_status=status,
                    )
                content = choice["message"]["content"]
                if not isinstance(content, str) or not content.strip():
                    raise ModelProviderError(
                        "MODEL_EMPTY_RESULT",
                        stop_batch=False,
                        retryable=True,
                        error_category="transient",
                        finish_reason=finish_reason,
                        http_status=status,
                    )
                normalized_content = _extract_json_content(content)
                diag["outcome"] = "success"
                return normalized_content
            except ModelProviderError:
                raise
            except (KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError):
                raise ModelProviderError(
                    "MODEL_BAD_JSON",
                    stop_batch=False,
                    retryable=False,
                    error_category="contract",
                    message_content=content,
                    finish_reason=diag.get("finish_reason"),
                    http_status=status,
                ) from None
        except ModelProviderError as exc:
            diag["outcome"] = "error"
            diag["error_code"] = exc.code
            diag["error_category"] = exc.error_category
            diag["stop_batch"] = exc.stop_batch
            diag["retryable"] = exc.retryable
            raise
        finally:
            key = None
            request = None
            diag["duration_ms"] = max(0, int(round((time.monotonic() - started) * 1000)))
            self._invocation_state.last = dict(diag)
            if self._observability is not None:
                self._observability.log_model_call(**diag)


def invoke_provider(
    provider: Any,
    system_prompt: str,
    user_prompt: str,
    correction_prompt: str | None = None,
    *,
    reasoning_effort: str = "low",
    thinking_enabled: bool = True,
    stage: str = "unknown",
    prompt_version: str = "",
    flags: dict[str, Any] | None = None,
    ref_id: str = "",
    attempt: int = 1,
) -> str:
    """Invoke a DeepSeekJSONProvider or minimal 2/3-arg test stub uniformly."""
    invoke_fn = getattr(provider, "invoke", provider)
    try:
        params = list(inspect.signature(invoke_fn).parameters.values())
    except (TypeError, ValueError):
        params = []
    accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
    accepts_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    param_names = {p.name for p in params}
    options = {
        "reasoning_effort": reasoning_effort,
        "thinking_enabled": thinking_enabled,
        "stage": stage,
        "prompt_version": prompt_version,
        "flags": flags,
        "ref_id": ref_id,
        "attempt": attempt,
    }
    supported = options if accepts_kwargs else {k: v for k, v in options.items() if k in param_names}
    positional_only_or_ok = [
        p for p in params if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if correction_prompt is None and not accepts_var_pos and len(positional_only_or_ok) == 2:
        return invoke_fn(system_prompt, user_prompt, **supported)
    return invoke_fn(system_prompt, user_prompt, correction_prompt, **supported)
