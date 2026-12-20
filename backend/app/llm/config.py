"""Building providers from the environment, without putting keys in configuration.

``LLM_PROVIDERS`` holds a JSON array of provider descriptions. A description names
the *environment variable* that holds its credential (``api_key_env``), never the
credential itself, so the configuration can be committed or logged.

An empty or absent ``LLM_PROVIDERS`` is not an error: it means this deployment has no
provider configured, and the router will report every model as ``unconfigured``
rather than pretending otherwise.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping

from app.llm.contracts import (
    LatencyClass,
    LlmError,
    ModelRole,
    ModelSpec,
    ProviderKind,
    ProviderSpec,
)

PROVIDERS_ENV = "LLM_PROVIDERS"


def _number(raw: object, default: float) -> float:
    """Coerce a JSON scalar to a float, refusing anything that is not one."""
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise LlmError(f"expected a number, got {type(raw).__name__}")
    try:
        return float(raw)
    except ValueError as error:
        raise LlmError(f"expected a number, got {raw!r}") from error


def _roles(raw: object, model_id: str) -> frozenset[ModelRole]:
    if not isinstance(raw, list) or not raw:
        raise LlmError(f"{model_id} must declare at least one role")
    roles: set[ModelRole] = set()
    for value in raw:
        try:
            roles.add(ModelRole(str(value)))
        except ValueError as error:
            raise LlmError(f"{model_id} declares unknown role {value!r}") from error
    return frozenset(roles)


def _model(raw: Mapping[str, object], provider_id: str) -> ModelSpec:
    model_id = str(raw.get("model_id") or "")
    if not model_id:
        raise LlmError(f"a model under {provider_id} has no model_id")
    try:
        latency = LatencyClass(str(raw.get("latency", LatencyClass.STANDARD)))
    except ValueError as error:
        raise LlmError(f"{model_id} declares unknown latency {raw.get('latency')!r}") from error
    return ModelSpec(
        model_id=model_id,
        provider_id=provider_id,
        roles=_roles(raw.get("roles"), model_id),
        context_window=int(_number(raw.get("context_window"), 0.0)),
        max_output_tokens=int(_number(raw.get("max_output_tokens"), 0.0)),
        input_cost_per_mtok=_number(raw.get("input_cost_per_mtok"), 0.0),
        output_cost_per_mtok=_number(raw.get("output_cost_per_mtok"), 0.0),
        latency=latency,
        structured_output=bool(raw.get("structured_output", True)),
    )


def _provider(raw: Mapping[str, object], env: Mapping[str, str]) -> ProviderSpec:
    provider_id = str(raw.get("provider_id") or "")
    if not provider_id:
        raise LlmError("a provider has no provider_id")
    try:
        kind = ProviderKind(str(raw.get("kind", ProviderKind.OPENAI_COMPATIBLE)))
    except ValueError as error:
        raise LlmError(f"{provider_id} declares unknown kind {raw.get('kind')!r}") from error
    base_url = str(raw.get("base_url") or "")
    if not base_url:
        raise LlmError(f"{provider_id} has no base_url")
    key_env = raw.get("api_key_env")
    api_key = env.get(str(key_env)) if key_env else None
    models = raw.get("models") or []
    if not isinstance(models, list) or not models:
        raise LlmError(f"{provider_id} declares no models")
    return ProviderSpec(
        provider_id=provider_id,
        kind=kind,
        base_url=base_url,
        api_key=api_key,
        timeout_seconds=_number(raw.get("timeout_seconds"), 30.0),
        max_retries=int(_number(raw.get("max_retries"), 2.0)),
        models=tuple(_model(item, provider_id) for item in models if isinstance(item, Mapping)),
        requires_key=bool(raw.get("requires_key", True)),
    )


def providers_from_env(env: Mapping[str, str] | None = None) -> tuple[ProviderSpec, ...]:
    """Parse ``LLM_PROVIDERS``. Returns an empty tuple when nothing is configured."""
    source = env if env is not None else os.environ
    raw = source.get(PROVIDERS_ENV, "").strip()
    if not raw:
        return ()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as error:
        raise LlmError(f"{PROVIDERS_ENV} is not valid JSON: {error.msg}") from error
    if not isinstance(parsed, list):
        raise LlmError(f"{PROVIDERS_ENV} must be a JSON array")
    return tuple(_provider(item, source) for item in parsed if isinstance(item, Mapping))
