"""Local KRW ledger. Locks protect mutations; status and quotes only read snapshots."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP
import hashlib
import json
import os
from pathlib import Path
import re
import time
from uuid import uuid4

from . import config, filelock_util, mcp_setup, public_rules

KST = timezone(timedelta(hours=9))
# Handles include queued work, not just workers currently executing a call.
_held = {}


def now():
    return datetime.now(KST)


def _clock():
    return now().astimezone(KST)


def _root():
    return config.data_dir() / "ledger"


def _unavailable(path=None):
    return mcp_setup.SetupError("ledger_unavailable", "비용 장부를 읽거나 쓸 수 없습니다. 설치 담당자에게 데이터 폴더 접근 권한을 확인하세요. 지우면 그 달 기록이 사라집니다.")


def settings():
    try:
        values = [Decimal(os.environ.get(name, default)) for name, default in (
            ("PP_CASE_CAP_KRW", "10000"), ("PP_MONTHLY_CAP_KRW", "50000"), ("PP_KRW_PER_USD", "1600"))]
        if any(not v.is_finite() or v <= 0 for v in values) or any(v != v.to_integral_value() for v in values[:2]):
            raise ValueError()
        return dict(case=int(values[0]), month=int(values[1]), rate=float(values[2]))
    except (ValueError, InvalidOperation, OverflowError):
        raise _unavailable() from None


def krw(usd, rate):
    value = Decimal(str(usd)) * Decimal(str(rate))
    if not value.is_finite() or value < 0:
        raise _unavailable()
    return int(value.to_integral_value(rounding=ROUND_CEILING))


def _private(path, mode="a+"):
    handle = os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT | (os.O_EXCL if "x" in mode else 0), 0o600), "r+", encoding="utf-8")
    os.chmod(path, 0o600)
    return handle


def _sync_dir(path):
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _write(path, value):
    temp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with _private(temp, "x+") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=1)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        _sync_dir(path.parent)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def _locked():
    root = _root()
    handle = None
    try:
        root.mkdir(parents=True, exist_ok=True)
        handle = _private(root / "ledger.lock")
        deadline = time.monotonic() + 5
        while True:
            try:
                filelock_util.lock_file(handle, nonblocking=True)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise _unavailable(root / "ledger.lock") from None
                time.sleep(.1)
        yield
    except OSError:
        raise _unavailable() from None
    finally:
        if handle:
            filelock_util.unlock_file(handle)
            handle.close()


def _documents():
    result = {}
    for path in sorted(_root().glob("????-??.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            if (doc["schema"] != "pp.ledger/1" or doc["month"] != path.stem or doc["tz"] != "+09:00"
                    or not isinstance(doc["entries"], list)):
                raise ValueError()
            seen = set()
            for entry in doc["entries"]:
                if (not re.fullmatch(r"le_[a-f0-9]{12}", entry["entry_id"]) or entry["entry_id"] in seen
                        or entry["status"] not in {"reserved", "settled", "settled_journal", "settled_late", "settled_manual"}
                        or entry["kind"] not in {"ask", "review", "law_check", "reask", "deep"}):
                    raise ValueError()
                seen.add(entry["entry_id"])
                for key in ("reserved_krw", "settled_krw"):
                    if key in entry and (type(entry[key]) is not int or entry[key] < 0):
                        raise ValueError()
                if "reserved_krw" not in entry or (entry["status"] != "reserved" and "settled_krw" not in entry):
                    raise ValueError()
                if not re.fullmatch(r"[a-f0-9]{32}", entry["run_id"]):
                    raise ValueError()
                if not Decimal(str(entry["rate_krw_per_usd"])).is_finite() or entry["rate_krw_per_usd"] <= 0:
                    raise ValueError()
            result[path.stem] = doc
        except (OSError, ValueError, TypeError, KeyError, InvalidOperation):
            raise _unavailable(path) from None
    return result


def _document(month, caps):
    return dict(schema="pp.ledger/1", month=month, tz="+09:00", cap_krw=caps["month"], entries=[])


def _totals(rows):
    return dict(settled=sum(e["settled_krw"] for e in rows if e["status"] != "reserved"),
                reserved=sum(e["reserved_krw"] for e in rows if e["status"] == "reserved"))


def _check(docs, usd, case_id, caps):
    amount = krw(usd, caps["rate"])
    month = _clock().strftime("%Y-%m")
    all_rows = [e for d in docs.values() for e in d["entries"]]
    def one(rows, cap):
        sums = _totals(rows)
        return dict(cap=cap, **sums, this=amount, after=sums["settled"] + sums["reserved"] + amount)
    result = {"case": one([e for e in all_rows if case_id and e.get("case_id") == case_id], caps["case"]) if case_id else None,
              "month": one(docs.get(month, {}).get("entries", []), caps["month"])}
    result["ok"] = all(v is None or v["after"] <= v["cap"] for v in (result["case"], result["month"]))
    return result


def cap_check(usd, case_id=None):
    if mcp_setup.mock_mode():
        return {"mode": "mock_bypass"}
    return _check(_documents(), usd, case_id, settings())


def quote(data, usd, case_id=None):
    """Add accounting fields only at the public Jobs estimate boundary."""
    mock = mcp_setup.mock_mode()
    rate = 0 if mock else settings()["rate"]
    expected = Decimal(str(data["estimated_cost_usd"]["mid"])) * Decimal(str(rate))
    data["estimated_cost_krw"] = dict(mid=int(expected.to_integral_value(rounding=ROUND_HALF_UP)),
                                     high=krw(data["estimated_cost_usd"]["high"], rate))
    data["cap_notice"] = public_rules.CAP_NOTICE
    data["reservation_krw"] = krw(usd, rate)
    data["cap_check"] = cap_check(usd, case_id or ("new-case" if data.get("kind") in {"review", "law_check", "reask"} else None))
    return data


def case_snapshot(case_id):
    """Refresh display copies under the caller's case lock, without taking a ledger lock."""
    if mcp_setup.mock_mode():
        return None
    try:
        rows = [e for doc in _documents().values() for e in doc["entries"] if e.get("case_id") == case_id]
    except mcp_setup.SetupError:
        # Free editing and exporting remain available if accounting is broken.
        return None
    totals = _totals(rows)
    return (dict(settled_krw=totals["settled"], reserved_krw=totals["reserved"]),
            {e["run_id"] for e in rows if e["status"] != "reserved" and not _run_active(e["run_id"])})


def _run_active(run_id):
    path = _root() / "runs" / (run_id + ".json")
    local = _held.get(str(path.resolve()))
    if local is not None and not local.closed:
        return True
    try:
        handle = path.with_suffix(".lock").open("r+")
    except FileNotFoundError:
        return False
    except OSError:
        return True  # Never discard pending work when its lock cannot be checked.
    with handle:
        try:
            filelock_util.lock_file(handle, nonblocking=True)
        except OSError:
            return True
        filelock_util.unlock_file(handle)
        return False


@dataclass
class Reservation:
    run_id: str
    month: str
    entry_id: str
    path: Path
    handle: object

    def close(self):
        if not self.handle.closed:
            filelock_util.unlock_file(self.handle)
            self.handle.close()
        _held.pop(str(self.path.resolve()), None)


def reserve(kind, usd, *, case_id=None, run_id=None):
    if mcp_setup.mock_mode():
        return None
    caps = settings()
    run_id = run_id or uuid4().hex
    if kind not in {"ask", "review", "law_check", "reask"} or not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise _unavailable()
    with _locked():
        docs = _documents()
        _cleanup(docs)
        check = _check(docs, usd, case_id, caps)
        for scope, code in (("case", "case_cap_reached"), ("month", "monthly_cap_reached")):
            part = check[scope]
            if part and part["after"] > part["cap"]:
                remaining = part["cap"] - part["settled"] - part["reserved"]
                current = _clock()
                next_month = (current.replace(day=28) + timedelta(days=4)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
                raise mcp_setup.SetupError(code, f"상한 {part['cap']:,}원 · 정산 {part['settled']:,}원 · 예약 {part['reserved']:,}원 · 이번 예약 {part['this']:,}원 · 남은 금액 {remaining:,}원. 다음 달 시작 {next_month.isoformat()}. 비용 한도를 낮춰 다시 견적하세요.")
        month = _clock().strftime("%Y-%m")
        directory = _root() / "runs"
        directory.mkdir(exist_ok=True)
        path = directory / (run_id + ".json")
        handle = _private(path.with_suffix(".lock"))
        try:
            filelock_util.lock_file(handle, nonblocking=True)
            with _private(path.with_suffix(".attempts.jsonl"), "x+") as journal:
                journal.flush()
                os.fsync(journal.fileno())
            _sync_dir(directory)
            reservation = Reservation(run_id, month, "le_" + uuid4().hex[:12], path, handle)
            entry = dict(entry_id=reservation.entry_id, kind=kind, run_id=run_id, case_id=case_id,
                         reserved_at=_clock().isoformat(), rate_krw_per_usd=caps["rate"], reserved_usd=usd,
                         reserved_krw=krw(usd, caps["rate"]), status="reserved", pid=os.getpid())
            doc = docs.setdefault(month, _document(month, caps))
            doc["cap_krw"] = caps["month"]
            doc["entries"].append(entry)
            _write(_root() / (month + ".json"), doc)
            _held[str(path.resolve())] = handle
            return reservation
        except BaseException:
            filelock_util.unlock_file(handle)
            handle.close()
            raise


def _journal(path):
    """Cleanup alone tolerates a torn final line; an interior error fails closed."""
    rows = []
    lines = path.read_bytes().splitlines()
    for number, line in enumerate(lines):
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            if number == len(lines) - 1:
                break
            raise _unavailable(path) from None
        try:
            index, entry = event["index"], event["entry"]
            if type(index) is not int or not 0 <= index <= len(rows) or not isinstance(entry, dict):
                raise ValueError()
            if index == len(rows):
                rows.append(entry)
            else:
                rows[index] = entry
            value = entry.get("cost_usd", entry["reserved_usd"])
            if value is None or not Decimal(str(value)).is_finite() or value < 0:
                raise ValueError()
        except (KeyError, TypeError, ValueError, InvalidOperation):
            raise _unavailable(path) from None
    return rows


def _cost(rows):
    try:
        values = [Decimal(str(e.get("cost_usd", e["reserved_usd"]))) for e in rows]
        if any(not v.is_finite() or v < 0 for v in values):
            raise ValueError()
        return float(sum(values, Decimal(0)))
    except (InvalidOperation, KeyError, TypeError, ValueError):
        raise _unavailable() from None


def _cleanup(docs):
    for month, doc in docs.items():
        changed = False
        for entry in doc["entries"]:
            if entry["status"] != "reserved":
                continue
            path = _root() / "runs" / (entry["run_id"] + ".json")
            if str(path.resolve()) in _held:
                continue
            handle = _private(path.with_suffix(".lock"))
            acquired = False
            try:
                try:
                    filelock_util.lock_file(handle, nonblocking=True)
                    acquired = True
                except OSError:
                    continue
                journal = path.with_suffix(".attempts.jsonl")
                if journal.exists():
                    rows = _journal(journal)
                    usd = _cost(rows)
                    entry["unknown_calls"] = sum(e.get("status") != "known" for e in rows)
                else:
                    usd = entry["reserved_usd"]
                    entry["needs_review"] = True
                entry.update(status="settled_journal", settled_usd=usd,
                             settled_krw=krw(usd, entry["rate_krw_per_usd"]), settled_at=_clock().isoformat(),
                             settle_reason="write_failed" if path.with_suffix(".settle_failed").exists() else "process_gone")
                changed = True
            finally:
                if acquired:
                    filelock_util.unlock_file(handle)
                handle.close()
        if changed:
            _write(_root() / (month + ".json"), doc)


def cleanup():
    if not mcp_setup.mock_mode() and _root().exists():
        settings()
        with _locked():
            _cleanup(_documents())


def settle(reservation, snapshot, reason=None):
    if reservation is None:
        return True
    try:
        with _locked():
            docs = _documents()
            doc = docs[reservation.month]
            entry = next(e for e in doc["entries"] if e["entry_id"] == reservation.entry_id)
            if entry["status"] in {"settled", "settled_late", "settled_manual"}:
                return True
            late = entry["status"] == "settled_journal"
            if late:
                entry["journal_settled_krw"] = entry["settled_krw"]
            usd = snapshot["cost_usd"]
            if usd is None:
                raise _unavailable(reservation.path)
            entry.update(status="settled_late" if late else "settled", settled_usd=usd,
                         settled_krw=krw(usd, entry["rate_krw_per_usd"]), settled_at=_clock().isoformat(),
                         unknown_calls=snapshot.get("unknown_calls", sum(e.get("status") != "known" for e in snapshot.get("attempts", []))), needs_review=False)
            if reason:
                entry["settle_reason"] = reason
            _write(_root() / (reservation.month + ".json"), doc)
            return True
    except (mcp_setup.SetupError, OSError, KeyError, StopIteration):
        # A separate durable marker survives failure to acquire/write the month file.
        try:
            with _private(reservation.path.with_suffix(".settle_failed")) as stream:
                stream.write("write_failed\n")
                stream.flush()
                os.fsync(stream.fileno())
            _sync_dir(reservation.path.parent)
        except OSError:
            pass
        return False


def record_deep(ledger):
    if mcp_setup.mock_mode() or not ledger.journal:
        return
    caps = settings()
    journal = "sha256:" + hashlib.sha256(str(ledger.journal.resolve()).encode()).hexdigest()
    with _locked():
        docs = _documents()
        previous = [e for d in docs.values() for e in d["entries"] if e["kind"] == "deep" and e.get("journal") == journal]
        start = max((e["to_index"] for e in previous), default=0)
        rows = ledger.snapshot()["attempts"]
        end = len(rows)
        if start >= end:
            return
        usd = _cost(rows[start:end])
        month = _clock().strftime("%Y-%m")
        doc = docs.setdefault(month, _document(month, caps))
        doc["entries"].append(dict(entry_id="le_" + uuid4().hex[:12], kind="deep", run_id=uuid4().hex,
            case_id=None, status="settled", reserved_usd=0, reserved_krw=0, settled_usd=usd,
            settled_krw=krw(usd, caps["rate"]), rate_krw_per_usd=caps["rate"], settled_at=_clock().isoformat(),
            unknown_calls=sum(e.get("status") != "known" for e in rows[start:end]),
            journal=journal, from_index=start, to_index=end))
        _write(_root() / (month + ".json"), doc)


def status():
    if mcp_setup.mock_mode():
        return dict(schema="pp.ledger_status/1", mode="mock_bypass", notice="비용 0원(체험 — 장부에 적지 않음)")
    caps, docs = settings(), _documents()
    month = _clock().strftime("%Y-%m")
    rows = docs.get(month, {}).get("entries", [])
    totals = _totals(rows)
    settled = [e for e in rows if e["status"] != "reserved"]
    opened = [dict(month=m, **{k: e[k] for k in ("entry_id", "kind", "reserved_krw")}) for m, d in docs.items() for e in d["entries"] if e["status"] == "reserved"]
    result = dict(schema="pp.ledger_status/1", month=month, tz="+09:00", rate_krw_per_usd=caps["rate"],
        caps=dict(month_krw=caps["month"], case_krw=caps["case"]),
        this_month=dict(settled_krw=totals["settled"], reserved_krw=totals["reserved"], remaining_krw=caps["month"] - totals["settled"] - totals["reserved"],
                        out_of_ledger_krw=sum(e["settled_krw"] for e in settled if e["kind"] == "deep"),
                        by_kind={k: sum(e["settled_krw"] for e in settled if e["kind"] == k) for k in ("ask", "review", "law_check", "reask", "deep")}),
        needs_review=sum(bool(e.get("needs_review")) for d in docs.values() for e in d["entries"]),
        open_reserved=opened, older_months_open=sum(e["month"] != month for e in opened))
    if result["needs_review"]:
        result["notice"] = "pp ledger resolve로 사람이 풀어야 합니다(제공자 콘솔 금액 필요)"
    return result


def resolve(entry_id, amount, reason, *, stream, output):
    if not stream.isatty():
        raise mcp_setup.SetupError("ledger_unavailable", "터미널에서 사람이 직접 pp ledger resolve를 실행하세요.")
    if type(amount) is not int or amount < 0 or not reason.strip():
        raise mcp_setup.SetupError("input_rejected")
    output.write("제공자 콘솔 금액을 확인한 항목 번호를 다시 입력하세요: ")
    output.flush()
    if stream.readline().strip() != entry_id:
        raise mcp_setup.SetupError("input_rejected")
    with _locked():
        docs = _documents()
        for month, doc in docs.items():
            for entry in doc["entries"]:
                if entry["entry_id"] == entry_id and entry.get("needs_review"):
                    entry["manual"] = dict(amount_krw=amount, reason=reason, at=_clock().isoformat(), previous_settled_krw=entry["settled_krw"])
                    entry.update(status="settled_manual", settled_krw=amount, needs_review=False)
                    _write(_root() / (month + ".json"), doc)
                    return entry
    raise mcp_setup.SetupError("input_rejected")
