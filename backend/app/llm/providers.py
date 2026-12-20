"""Real HTTP clients for the two request shapes the router supports.

Both shapes are simple enough to implement directly, which avoids a dependency on
any vendor SDK. The client raises a typed error rather than returning a sentinel, so
the router can decide between retrying and falling back without inspecting strings.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.llm.contracts import (
    AuthProviderError,
    LlmError,
    PermanentProviderError,
    ProviderKind,
    ProviderSpec,
    TransientProviderError,
)

#: Errors httpx raises that are worth another attempt.
_TRANSIENT_EXCEPTIONS = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    status_code: int
    latency_ms: int


def _estimate_tokens(text: str) -> int:
    """A rough count used only when a provider omits usage. Never billed as exact."""

    return max(1, len(text) // 4)


def _classify(response: httpx.Response, provider: ProviderSpec) -> None:
    status = response.status_code
    if status < 400:
        return
    detail = response.text[:200]
    if status in (401, 403):
        raise AuthProviderError(f"{provider.provider_id} rejected the credential ({status})")
    if status in (408, 409, 425, 429) or status >= 500:
        raise TransientProviderError(f"{provider.provider_id} returned {status}: {detail}")
    raise PermanentProviderError(f"{provider.provider_id} returned {status}: {detail}")


def _openai_body(provider: ProviderSpec, model_id: str, request: Any) -> dict[str, Any]:
    messages: list[dict[str, str]] = []
    if request.system:
        messages.append({"role": "system", "content": request.system})
    messages.append({"role": "user", "content": request.prompt})
    body: dict[str, Any] = {
        "model": model_id,
        "messages": messages,
        "max_tokens": request.max_output_tokens,
    }
    if request.required_keys:
        body["response_format"] = {"type": "json_object"}
    return body


def _openai_url(provider: ProviderSpec) -> str:
    base = provider.base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def _openai_headers(provider: ProviderSpec) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if provider.api_key:
        headers["Authorization"] = f"Bearer {provider.api_key}"
    return headers


def _anthropic_url(provider: ProviderSpec) -> str:
    base = provider.base_url.rstrip("/")
    if base.endswith("/messages"):
        return base
    return f"{base}/v1/messages"


def _anthropic_headers(provider: ProviderSpec) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "anthropic-version": "2023-06-01"}
    if provider.api_key:
        headers["x-api-key"] = provider.api_key
    return headers


def _anthropic_body(provider: ProviderSpec, model_id: str, request: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model_id,
        "max_tokens": request.max_output_tokens,
        "messages": [{"role": "user", "content": request.prompt}],
    }
    if request.system:
        body["system"] = request.system
    return body


def _openai_completion(
    payload: dict[str, Any], response: httpx.Response, started: float, prompt: str
) -> Completion:
    choices = payload.get("choices") or []
    if not choices:
        raise PermanentProviderError("the response contained no choices")
    message = choices[0].get("message") or {}
    text = message.get("content")
    if not isinstance(text, str) or not text.strip():
        raise PermanentProviderError("the response contained no text")
    usage = payload.get("usage") or {}
    return Completion(
        text=text,
        input_tokens=int(usage.get("prompt_tokens") or _estimate_tokens(prompt)),
        output_tokens=int(usage.get("completion_tokens") or _estimate_tokens(text)),
        status_code=response.status_code,
        latency_ms=int((time.perf_counter() - started) * 1000),
    )


def _anthropic_completion(
    payload: dict[str, Any], response: httpx.Response, started: float, prompt: str
) -> Completion:
    blocks = payload.get("content") or []
    text = "".join(block.get("text", "") for block in blocks if isinstance(block, dict))
    if not text.strip():
        raise PermanentProviderError("the response contained no text")
    usage = payload.get("usage") or {}
    return Completion(
        text=text,
        input_tokens=int(usage.get("input_tokens") or _estimate_tokens(prompt)),
        output_tokens=int(usage.get("output_tokens") or _estimate_tokens(text)),
        status_code=response.status_code,
        latency_ms=int((time.perf_counter() - started) * 1000),
    )


def complete(
    provider: ProviderSpec,
    model_id: str,
    request: Any,
    *,
    client: httpx.Client | None = None,
) -> Completion:
    """Send one request and return its text and usage, or raise a typed error."""
    if not provider.configured:
        raise PermanentProviderError(f"{provider.provider_id} has no credential configured")

    if provider.kind is ProviderKind.OPENAI_COMPATIBLE:
        url, headers = _openai_url(provider), _openai_headers(provider)
        body = _openai_body(provider, model_id, request)
        parse = _openai_completion
    elif provider.kind is ProviderKind.ANTHROPIC_COMPATIBLE:
        url, headers = _anthropic_url(provider), _anthropic_headers(provider)
        body = _anthropic_body(provider, model_id, request)
        parse = _anthropic_completion
    else:  # pragma: no cover - the enum makes this unreachable
        raise LlmError(f"unsupported provider kind {provider.kind}")

    started = time.perf_counter()
    owned = client is None
    session = client or httpx.Client(timeout=provider.timeout_seconds)
    try:
        response = session.post(url, headers=headers, json=body, timeout=provider.timeout_seconds)
    except _TRANSIENT_EXCEPTIONS as error:
        raise TransientProviderError(
            f"{provider.provider_id} could not be reached: {type(error).__name__}"
        ) from error
    finally:
        if owned:
            session.close()

    _classify(response, provider)
    try:
        payload = response.json()
    except json.JSONDecodeError as error:
        raise PermanentProviderError(f"{provider.provider_id} returned invalid JSON") from error
    prompt = f"{request.system or ''}{request.prompt}"
    return parse(payload, response, started, prompt)
