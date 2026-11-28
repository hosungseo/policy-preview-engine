"""Allowlisted sentence calls with shared masking and reserved paid execution."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from typing import Callable
from contextlib import contextmanager
from contextvars import ContextVar

from . import budget, config, net, provider_safety

MOCK: dict[str, Callable[[str, str], dict]] = {}

_transport = ContextVar("pp_llm_transport", default=None)
_transport_rules = ContextVar("pp_llm_transport_rules", default="")
_transport_identity = ContextVar("pp_llm_transport_identity", default=None)


@contextmanager
def use_transport(transport, *, system_rules="", provider_name="request", model=None):
    token = _transport.set(transport)
    rules_token = _transport_rules.set(system_rules)
    identity_token = _transport_identity.set((provider_name, model))
    try:
        yield
    finally:
        _transport.reset(token)
        _transport_rules.reset(rules_token)
        _transport_identity.reset(identity_token)


class LLMError(RuntimeError):
    pass


def _env(name: str, default: str = "") -> str:
    value = (os.environ.get(name) or "").strip()
    return value or default


def provider() -> str:
    if _transport_identity.get() is not None:
        return _transport_identity.get()[0]
    if _env('PP_LLM_PROVIDER').lower() == 'mock':
        return 'mock'
    from . import providers
    return providers.resolve_config().sentence.provider


def mock_handler(task: str):
    def register(fn):
        MOCK[task] = fn
        return fn
    return register


def seed_of(text: str) -> int:
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:12], 16)


def extract_json(text: str) -> dict:
    s = (text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", s, re.DOTALL)
    if fenced:
        s = fenced.group(1)
    else:
        found = re.search(r"\{.*\}", s, re.DOTALL)
        if not found:
            raise LLMError("provider_json_missing")
        s = found.group(0)
    try:
        data = json.loads(s)
    except json.JSONDecodeError as e:
        raise LLMError("provider_json_invalid") from None
    if not isinstance(data, dict):
        raise LLMError("JSON root is not an object")
    return data


def _call(task: str, system: str, prompt: str, model: str, timeout: int) -> str:
    transport = _transport.get()
    if transport is not None:
        return transport(task, system, prompt, model, timeout)
    kind = provider()
    if kind == "mock":
        return _mock(task, system, prompt)
    from . import service,paid_boundary
    paid_boundary.require_reservation()
    return service._api_transport(service.Credentials.from_env())(task,system,prompt,model,timeout)


def model_label(model: str, task: str | None = None) -> str:
    """The model actually used for a slot, for the run's record."""
    if _transport_identity.get() is not None and _transport_identity.get()[1]:
        return _transport_identity.get()[1]
    if provider()=='mock':return model
    from . import providers
    return providers.resolve_config().sentence.model


def _mock(task: str, system: str, prompt: str) -> str:
    from . import mock  # noqa: F401  (registers handlers)

    if task not in MOCK:
        raise LLMError(f"no mock handler for task {task!r}")
    return json.dumps(MOCK[task](system, prompt), ensure_ascii=False)


def complete_json(task: str, system: str, prompt: str, *, model: str,
                  validate: Callable[[dict], dict] | None = None,
                  retries: int = 2, timeout: int = 300) -> dict:
    """Call the model, parse one JSON object, validate it; retry on any failure."""
    from . import paid_boundary
    system=paid_boundary.mask_text(system + _transport_rules.get())
    prompt=paid_boundary.mask_text(prompt)
    if _transport.get() is None and provider()!='mock':paid_boundary.require_reservation()
    last: Exception | None = None
    retries = budget.retries_limit(retries)
    for attempt in range(retries + 1):
        try:
            transport = _transport.get()
            if transport is None and provider() != 'mock':
                from . import service
                credentials=service.Credentials.from_env()
                credentials.require()
                transport = service._api_transport(credentials)
            prepared = transport.prepare(task, system, prompt, model) if hasattr(transport, "prepare") else None
            with budget.attempt(f"llm:{task}", [system, prompt], prepared=prepared, mock=provider() == "mock" and _transport.get() is None, cli=provider() == "cli" and transport is None):
                raw = transport.send(prepared, timeout) if prepared else _call(task, system, prompt, model, timeout)
            budget.check_output(raw)
            data = extract_json(raw)
            return validate(data) if validate else data
        except (LLMError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
            from . import providers
            if isinstance(e,providers.ProviderError):
                raise
            last = e
            if str(e) in {'provider_contract_pending','unsupported_endpoint','model_opt_in_required'} or re.fullmatch(r'provider_http_(?:400|401|403)',str(e)):
                break
            if provider() != "mock":
                time.sleep(3 * (attempt + 1))
    # Local configuration errors remain actionable; arbitrary validator/provider text never leaves here.
    local_messages = {
        'provider_contract_pending', 'unsupported_endpoint', 'model_opt_in_required', 'provider_connection_failed', 'provider_output_truncated', 'provider_cli_failed', 'provider_json_missing', 'provider_json_invalid', 'provider_response_invalid',
        'JSON root is not an object',
    }
    detail = str(last)
    if detail not in local_messages and not re.fullmatch(r'provider_http_[1-5]\d\d', detail):
        detail = 'provider_call_failed'
    raise LLMError(provider_safety.redact(detail)) from None
