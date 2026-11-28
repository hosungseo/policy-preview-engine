"""Per-run limits shared by every role and worker, including unsuccessful attempts."""
from __future__ import annotations

import contextvars
import json
import math
import os
import threading
from concurrent.futures import ThreadPoolExecutor as _Executor
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path


class BudgetExceeded(RuntimeError):
    """Terminal: never retry this exception as a model failure."""


@dataclass(frozen=True)
class Limits:
    max_calls: int = 100_000
    max_output_tokens: int = 16_384
    max_retries: int = 2
    max_concurrency: int = 8
    max_cost_usd: float | None = 10.0

    def __post_init__(self):
        for name in ("max_calls", "max_output_tokens", "max_concurrency"):
            if isinstance(getattr(self, name), bool) or not isinstance(getattr(self, name), int) or getattr(self, name) < 1:
                raise ValueError(f"{name} must be a positive integer")
        if isinstance(self.max_retries, bool) or not isinstance(self.max_retries, int) or self.max_retries < 0:
            raise ValueError("max_retries must be nonnegative")
        if self.max_cost_usd is not None and (not math.isfinite(self.max_cost_usd) or self.max_cost_usd < 0):
            raise ValueError("max_cost_usd must be finite and nonnegative")


_current = contextvars.ContextVar("pp_budget", default=None)
_prices = contextvars.ContextVar("pp_prices", default=None)
_receipt = contextvars.ContextVar("pp_budget_receipt", default=None)
_task = contextvars.ContextVar("pp_budget_task", default=None)
TASK_OUTPUT_CAPS = {"review_lens": 3000, "law_extract": 2000, "law_judge": 1000, "react": 1024,
                    "reader_select": 512, "reader_answer": 512, "reach_judge": 512}


def current():
    return _current.get()


class ThreadPoolExecutor(_Executor):
    """Preserve this run's budget in nested worker threads; separate runs stay separate."""
    def submit(self, fn, /, *args, **kwargs):
        return super().submit(contextvars.copy_context().run, fn, *args, **kwargs)


def record_usage(usage):
    from .provider_safety import usage as clean_usage
    usage = clean_usage(usage)
    receipt = _receipt.get()
    if receipt is not None:
        receipt["usage"] = usage
    ledger = current()
    tokens = (usage or {}).get("output_tokens", (usage or {}).get("completion_tokens"))
    if ledger is not None and tokens is not None and int(tokens) > (receipt.get("output_cap",output_limit()) if receipt is not None else output_limit()):
        ledger.stopped = True
        raise BudgetExceeded("provider exceeded the requested output token limit")


def output_limit(default=16_384, task=None):
    task = task if task is not None else _task.get()
    return min(default, TASK_OUTPUT_CAPS.get(task, default), current().limits.max_output_tokens if current() else default)


def call_reservation(task, payload, rates, *, limits=None):
    """Same serialized payload and task cap for quotes and dispatch reservations."""
    limits = limits or (current().limits if current() else Limits())
    output = min(limits.max_output_tokens, TASK_OUTPUT_CAPS.get(task, limits.max_output_tokens))
    tokens = len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) + 1024
    from .model_rates import for_input
    price = for_input(rates, tokens)
    return (tokens * price[0] + output * price[1]) / 1e6


def retries_limit(requested):
    return min(requested, current().limits.max_retries) if current() else requested


def check_output(raw):
    """Fail closed on a provider ignoring the requested cap (including CLI/typed APIs)."""
    ledger = current()
    if ledger is not None and len(raw.encode("utf-8")) > output_limit() * 4:
        ledger.stopped = True
        raise BudgetExceeded("model output exceeded the run output length limit")


@contextmanager
def use_prices(rates):
    token = _prices.set(rates)
    try:
        yield
    finally:
        _prices.reset(token)


def price_overrides():
    return _prices.get()


def prices(role, mock=False):
    if mock:
        return (0.0, 0.0)
    if _prices.get() is not None:
        return _prices.get()[role]
    if role == "jev":
        from . import jev
        if not jev.custom_endpoint():
            return (jev.price_per_m_input(), 0.0)
    prefix = "PP_JEV" if role == "jev" else "PP_LLM"
    values = tuple(os.environ.get(prefix + suffix) for suffix in ("_INPUT_USD_PER_M", "_OUTPUT_USD_PER_M"))
    if any(v is None for v in values):
        return None
    result = tuple(float(v) for v in values)
    if any(not math.isfinite(v) or v < 0 for v in result):
        raise ValueError("model prices must be finite and nonnegative")
    return result


class Budget:
    def __init__(self, limits=None, path: Path | None = None, *, lock_handle=None, account_deep=False):
        self.limits = limits or Limits()
        self.path = path
        self.lock_handle = lock_handle
        self.account_deep = account_deep
        self.lock = threading.RLock()
        self.slots = threading.BoundedSemaphore(self.limits.max_concurrency)
        self.journal = path.with_suffix(".attempts.jsonl") if path else None
        self._reload()
        self.stopped = False

    def _reload(self):
        path = self.path
        self.entries = []
        if self.journal and self.journal.exists():
            for line in self.journal.read_text(encoding="utf-8").splitlines():
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    # A torn final write is not a license to call again.
                    raise BudgetExceeded("budget journal is incomplete; manual accounting is required")
                index = event["index"]
                if index == len(self.entries):
                    self.entries.append(event["entry"])
                else:
                    self.entries[index] = event["entry"]
        elif path and path.exists():
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved.get("calls", 0) and "attempts" not in saved:
                raise BudgetExceeded("budget attempt journal is missing; manual accounting is required")
            self.entries = saved.get("attempts", [])
        self.spent = float(sum((Decimal(str(e.get("cost_usd", e["reserved_usd"]) or 0)) for e in self.entries),Decimal(0)))
        self.unknown = sum(e.get("status") != "known" for e in self.entries)
        self.unpriced = sum(e.get("reserved_usd") is None for e in self.entries)

    def snapshot(self):
        with self.lock:
            return {"limits": asdict(self.limits), "calls": len(self.entries),
                    "cost_usd": None if self.unpriced else self.spent,
                    "reserved_cost_usd": None if self.unpriced else self.spent,
                    "cost_status": "unknown" if self.unknown else "known",
                    "attempts": [dict(e) for e in self.entries]}

    def _save(self, index):
        if self.path:
            fd = os.open(self.journal, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as stream:
                os.chmod(self.journal, 0o600)
                stream.write(json.dumps({"index": index, "entry": self.entries[index]}, ensure_ascii=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            # The journal is authoritative. Batch the optional summary to scope exit.

    def _summary(self):
        if self.path:
            from .monthly import _write
            _write(self.path, {"limits": asdict(self.limits), "calls": len(self.entries),
                "cost_usd": None if self.unpriced else self.spent,
                "cost_status": "unknown" if self.unknown else "known", "journal": self.journal.name})

    @contextmanager
    def scope(self):
        from . import mcp_setup,monthly
        if not self.account_deep or mcp_setup.mock_mode():
            with self._scope():yield self
            return
        if self.entries:
            raise mcp_setup.SetupError('estimate_required','심층 유료 재실행은 새 견적과 새 실행 폴더가 필요합니다.')
        if self.limits.max_cost_usd is None:
            raise mcp_setup.SetupError('estimate_required')
        from hashlib import sha256
        from uuid import uuid4
        original=self.path
        case_id='deep_'+(sha256(str(original.resolve()).encode()).hexdigest()[:24] if original else uuid4().hex)
        reservation=monthly.reserve('deep',self.limits.max_cost_usd,case_id=case_id)
        self.path=reservation.path
        self.journal=self.path.with_suffix('.attempts.jsonl')
        self.lock_handle=reservation.handle
        self.monthly_reserved=True
        try:
            with self._scope():yield self
        finally:
            try:
                monthly.settle(reservation,self.snapshot())
                if original is not None:monthly._write(original,self.snapshot())
            finally:
                reservation.close()
                self.monthly_reserved=False
                self.path=original
                self.journal=original.with_suffix('.attempts.jsonl') if original else None
                self.lock_handle=None

    @contextmanager
    def _scope(self):
        from .filelock_util import lock_file, unlock_file
        handle = self.lock_handle
        owns_handle = handle is None and self.path is not None
        token = task_token = None
        try:
            if owns_handle:
                handle = os.fdopen(os.open(self.path.with_suffix(".lock"), os.O_RDWR | os.O_CREAT, 0o600), "a+")
                os.chmod(self.path.with_suffix(".lock"), 0o600)
                try:
                    lock_file(handle, nonblocking=True)
                except OSError as e:
                    handle.close()
                    handle = None
                    raise BudgetExceeded("another process is already using this run budget") from e
            if handle:
                if handle.closed:
                    raise BudgetExceeded("run budget lock is closed")
                self._reload()
            token = _current.set(self)
            task_token = _task.set(None)
            try:
                yield self
            finally:
                self._summary()
        finally:
            if token is not None:
                _current.reset(token)
                _task.reset(task_token)
            if handle and owns_handle:
                unlock_file(handle)
                handle.close()

    @contextmanager
    def attempt(self, role, payload, *, mock=False, cli=False, prepared=None):
        with self.slots:
            rate = prepared.rates if prepared else None if cli else prices("jev" if role.startswith("jev:") else "llm", mock)
            task = role.partition(":")[2] if role.startswith("llm:") else None
            _task.set(task)  # check_output runs after this attempt, in this thread's context.
            reserved = prepared.reservation if prepared else call_reservation(task, payload, rate, limits=self.limits) if rate else None
            with self.lock:
                spent = self.spent
                cap = self.limits.max_cost_usd
                if (self.stopped or len(self.entries) >= self.limits.max_calls or
                    (cap is not None and (reserved is None or cli or Decimal(str(spent)) + Decimal(str(reserved)) > Decimal(str(cap))))):
                    self.stopped = True
                    raise BudgetExceeded("run limit reached or monetary cost cannot be bounded; use a new run or explicit limits")
                entry = {"role": role, "reserved_usd": reserved, "status": "unknown", **(prepared.receipt() if prepared else {})}
                self.entries.append(entry)
                index = len(self.entries) - 1
                self.spent = float(Decimal(str(self.spent)) + Decimal(str(reserved or 0)))
                self.unknown += 1
                self.unpriced += reserved is None
                self._save(index)  # keep the reservation even after process death or timeout
            receipt = {"output_cap":prepared.output_cap} if prepared and prepared.spec.role=="sentence" else {}
            token = _receipt.set(receipt)
            try:
                yield
            finally:
                _receipt.reset(token)
                with self.lock:
                    usage = receipt.get("usage")
                    if mock:
                        usage = {"input_tokens": 0, "output_tokens": 0}
                    if rate and usage is not None:
                        inp = usage.get("input_tokens", usage.get("prompt_tokens"))
                        out = usage.get("output_tokens", usage.get("completion_tokens"))
                        if inp is not None and (out is not None or rate[1] == 0):
                            from .model_rates import for_input
                            actual_rate = for_input(rate, max(0, int(inp)))
                            cost = (prepared.actual_cost(max(0,int(inp)),max(0,int(out or 0))) if prepared else
                                    (max(0, int(inp)) * actual_rate[0] + max(0, int(out or 0)) * actual_rate[1]) / 1e6)
                            self.unknown -= 1
                            entry.update(status="known", cost_usd=cost, usage=usage)
                            if prepared and cost > reserved:
                                entry["overrun"] = True
                                self.stopped = True
                            self.spent = float(sum((Decimal(str(e.get("cost_usd", e["reserved_usd"]) or 0)) for e in self.entries),Decimal(0)))
                            if self.limits.max_cost_usd is not None and self.spent >= self.limits.max_cost_usd and cost:
                                self.stopped = True
                    self._save(index)


@contextmanager
def attempt(role, payload, **kwargs):
    if current():
        with current().attempt(role, payload, **kwargs):
            yield
    else:
        yield
