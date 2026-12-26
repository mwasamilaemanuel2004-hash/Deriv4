"""Real HTTP clients for the two request shapes the router supports.

Both shapes are simple enough to implement on the standard library, which keeps the
container free of a dependency it does not declare. The client raises a typed error
rather than returning a sentinel, so the router can decide between retrying and
falling back without inspecting strings.
"""

from __future__ import annotations

import http.client
import json
import ssl
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from app.llm.contracts import (
    AuthProviderError,
    LlmError,
    PermanentProviderError,
    ProviderKind,
    ProviderSpec,
    RouteRequest,
    TransientProviderError,
)


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    status_code: int
    latency_ms: int


@dataclass(frozen=True)
class _Response:
    status_code: int
    body: str


def _estimate_tokens(text: str) -> int:
    """A rough count used only when a provider omits usage. Never billed as exact."""

    return max(1, len(text) // 4)


def _classify(response: _Response, provider: ProviderSpec) -> None:
    status = response.status_code
    if status < 400:
        return
    detail = response.body[:200]
    if status in (401, 403):
        raise AuthProviderError(f"{provider.provider_id} rejected the credential ({status})")
    if status in (408, 409, 425, 429) or status >= 500:
        raise TransientProviderError(f"{provider.provider_id} returned {status}: {detail}")
    raise PermanentProviderError(f"{provider.provider_id} returned {status}: {detail}")


def _openai_url(provider: ProviderSpec) -> str:
    base = provider.base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def _anthropic_url(provider: ProviderSpec) -> str:
    base = provider.base_url.rstrip("/")
    if base.endswith("/messages"):
        return base
    return f"{base}/v1/messages"


def _openai_headers(provider: ProviderSpec) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if provider.api_key:
        headers["Authorization"] = f"Bearer {provider.api_key}"
    return headers


def _anthropic_headers(provider: ProviderSpec) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "anthropic-version": "2023-06-01"}
    if provider.api_key:
        headers["x-api-key"] = provider.api_key
    return headers


def _openai_body(model_id: str, request: RouteRequest) -> dict[str, Any]:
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


def _anthropic_body(model_id: str, request: RouteRequest) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model_id,
        "max_tokens": request.max_output_tokens,
        "messages": [{"role": "user", "content": request.prompt}],
    }
    if request.system:
        body["system"] = request.system
    return body


def _openai_completion(
    payload: dict[str, Any], response: _Response, started: float, prompt: str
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
    payload: dict[str, Any], response: _Response, started: float, prompt: str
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


def _endpoint(url: str, provider: ProviderSpec) -> tuple[str, str, int | None, bool]:
    """Split a base URL into (scheme, host, port, secure), refusing anything but HTTP(S).

    A provider URL comes from configuration, but configuration is still input. A
    ``file://`` base URL would turn a model call into a local file read.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise PermanentProviderError(f"{provider.provider_id} has a base URL that is not http or https")
    return parts.scheme, parts.hostname, parts.port, parts.scheme == "https"


def _post(
    url: str, headers: dict[str, str], body: dict[str, Any], timeout: float, provider: ProviderSpec
) -> _Response:
    scheme, host, port, secure = _endpoint(url, provider)
    parts = urlsplit(url)
    path = parts.path or "/"
    if parts.query:
        path = f"{path}?{parts.query}"
    payload = json.dumps(body).encode()

    if secure:
        connection: http.client.HTTPConnection = http.client.HTTPSConnection(
            host, port, timeout=timeout, context=ssl.create_default_context()
        )
    else:
        connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        connection.request("POST", path, body=payload, headers=headers)
        response = connection.getresponse()
        return _Response(status_code=response.status, body=response.read().decode("utf-8", "replace"))
    except (OSError, http.client.HTTPException) as error:
        raise TransientProviderError(
            f"{provider.provider_id} could not be reached: {type(error).__name__}"
        ) from error
    finally:
        connection.close()


def complete(provider: ProviderSpec, model_id: str, request: RouteRequest) -> Completion:
    """Send one request and return its text and usage, or raise a typed error."""
    if not provider.configured:
        raise PermanentProviderError(f"{provider.provider_id} has no credential configured")

    if provider.kind is ProviderKind.OPENAI_COMPATIBLE:
        url, headers, body, parse = (
            _openai_url(provider),
            _openai_headers(provider),
            _openai_body(model_id, request),
            _openai_completion,
        )
    elif provider.kind is ProviderKind.ANTHROPIC_COMPATIBLE:
        url, headers, body, parse = (
            _anthropic_url(provider),
            _anthropic_headers(provider),
            _anthropic_body(model_id, request),
            _anthropic_completion,
        )
    else:  # pragma: no cover - the enum makes this unreachable
        raise LlmError(f"unsupported provider kind {provider.kind}")

    started = time.perf_counter()
    response = _post(url, headers, body, provider.timeout_seconds, provider)
    _classify(response, provider)
    try:
        payload = json.loads(response.body)
    except json.JSONDecodeError as error:
        raise PermanentProviderError(f"{provider.provider_id} returned invalid JSON") from error
    prompt = f"{request.system or ''}{request.prompt}"
    return parse(payload, response, started, prompt)
