"""§11-11: durable reservations with fake usage and no external transport."""
import io
import json
import multiprocessing
import os
from pathlib import Path
import stat
from datetime import datetime, timezone, timedelta

import pytest

from pp import budget, cli, config, llm, mcp_setup, monthly, service


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PP_LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("PP_KRW_PER_USD", "1600")
    monkeypatch.setenv("PP_CASE_CAP_KRW", "10000")
    monkeypatch.setenv("PP_MONTHLY_CAP_KRW", "50000")
    monkeypatch.setattr(service.urllib.request, "urlopen", lambda *a, **k: pytest.fail("network forbidden"))


def entries():
    return [e for p in sorted((config.data_dir() / "ledger").glob("????-??.json"))
            for e in json.loads(p.read_text())["entries"]]


def finish(reservation, cost=0, unknown=0):
    try:
        return monthly.settle(reservation, {"cost_usd": cost, "attempts": [], "unknown_calls": unknown})
    finally:
        reservation.close()


@pytest.mark.parametrize("cap,code,case_id", [("PP_CASE_CAP_KRW", "case_cap_reached", "cs_12345678"),
                                                ("PP_MONTHLY_CAP_KRW", "monthly_cap_reached", None)])
def test_exact_cap_passes_one_won_less_rejects(monkeypatch, cap, code, case_id):
    monkeypatch.setenv(cap, "1600")
    r = monthly.reserve("review" if case_id else "ask", 1, case_id=case_id)
    assert entries()[0]["reserved_krw"] == 1600
    with pytest.raises(mcp_setup.SetupError) as err:
        monthly.reserve("ask" if not case_id else "review", 1 / 1600, case_id=case_id)
    assert err.value.code == code
    finish(r)
    monkeypatch.setenv(cap, "1599")
    with pytest.raises(mcp_setup.SetupError) as err:
        monthly.reserve("ask" if not case_id else "review", 1, case_id=case_id)
    assert err.value.code == code


@pytest.mark.parametrize("name", ["PP_CASE_CAP_KRW", "PP_MONTHLY_CAP_KRW", "PP_KRW_PER_USD"])
@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "oops"])
def test_invalid_configuration_fails_closed(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(mcp_setup.SetupError) as err:
        monthly.reserve("ask", 1)
    assert err.value.code == "ledger_unavailable"


def test_refund_unknown_usage_and_private_files():
    r = monthly.reserve("review", .1, case_id="cs_12345678")
    ledger = budget.Budget(budget.Limits(max_cost_usd=.1), r.path, lock_handle=r.handle)
    with ledger.scope(), budget.use_prices({"llm": (1, 5)}):
        with ledger.attempt("llm:law_judge", ["s", "p"]):
            budget.record_usage({"input_tokens": 100, "output_tokens": 20})
        with ledger.attempt("llm:law_judge", ["s", "p"]):
            pass
    snapshot = ledger.snapshot()
    assert snapshot["cost_status"] == "unknown"
    monthly.settle(r, snapshot)
    r.close()
    entry = entries()[0]
    expected = monthly.krw(snapshot["cost_usd"], 1600)
    assert entry["settled_krw"] == expected < entry["reserved_krw"]
    assert entry["unknown_calls"] == 1
    assert monthly.status()["this_month"]["remaining_krw"] == 50000 - expected
    for p in (config.data_dir() / "ledger").rglob("*"):
        if p.is_file():
            assert stat.S_IMODE(p.stat().st_mode) == 0o600, p
            assert "input_tokens" not in p.read_text() or p.parent.name == "runs"


def test_reservation_binds_kst_month_rate_and_case_across_months(monkeypatch):
    clock = datetime(2026, 11, 30, 14, 59, 59, tzinfo=timezone.utc)
    monkeypatch.setattr(monthly, "now", lambda: clock)
    r = monthly.reserve("review", 1, case_id="cs_12345678")
    monkeypatch.setenv("PP_KRW_PER_USD", "2000")
    clock += timedelta(seconds=2)
    finish(r, .000626)
    assert entries()[0]["settled_krw"] == 2
    assert entries()[0]["rate_krw_per_usd"] == 1600
    assert monthly.status()["this_month"]["settled_krw"] == 0
    assert monthly.cap_check(1, case_id="cs_12345678")["case"]["settled"] == 2


def test_queued_reservations_keep_locks_until_settlement():
    a = monthly.reserve("ask", 10)
    b = monthly.reserve("ask", 10)
    assert [e["status"] for e in entries()] == ["reserved", "reserved"]
    with budget.Budget(path=a.path, lock_handle=a.handle).scope():
        monthly.cleanup()
        assert entries()[0]["status"] == "reserved"
    finish(a, .01)
    assert monthly.settle(a, {"cost_usd": .1})
    assert entries()[0]["settled_krw"] == 16
    finish(b)


def _reserve_worker(root, ready, release, count=1):
    os.environ["PP_DATA_DIR"] = root
    reservations = [monthly.reserve("ask", 10) for _ in range(count)]
    ready.send([r.run_id for r in reservations])
    release.recv()


def test_other_process_queued_run_survives_cleanup_and_dead_queue_refunds():
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    release, waiting = ctx.Pipe()
    process = ctx.Process(target=_reserve_worker, args=(str(config.data_dir()), child, waiting, 3))
    process.start()
    try:
        assert parent.poll(15)
        assert len(parent.recv()) == 3
        monthly.cleanup()
        assert all(e["status"] == "reserved" for e in entries())
        process.terminate()
        process.join(10)
        monthly.cleanup()
        assert all(e["status"] == "settled_journal" and e["settled_krw"] == 0
                   and not e.get("needs_review") for e in entries())
        assert monthly.status()["this_month"]["remaining_krw"] == 50000
    finally:
        if process.is_alive():
            process.terminate()
        process.join(10)


def _compete(root, barrier, results):
    os.environ["PP_DATA_DIR"] = root
    os.environ["PP_MONTHLY_CAP_KRW"] = "1600"
    barrier.wait()
    try:
        r = monthly.reserve("ask", 1)
        results.put("reserved")
        # Full settlement keeps the cap occupied even after the process exits.
        finish(r, 1)
    except mcp_setup.SetupError as exc:
        results.put(exc.code)


def test_two_processes_cannot_overspend():
    ctx = multiprocessing.get_context("spawn")
    barrier, results = ctx.Barrier(2), ctx.Queue()
    workers = [ctx.Process(target=_compete, args=(str(config.data_dir()), barrier, results)) for _ in range(2)]
    for p in workers:
        p.start()
    for p in workers:
        p.join(15)
        assert p.exitcode == 0
    assert sorted(results.get(timeout=5) for _ in workers) == ["monthly_cap_reached", "reserved"]


@pytest.mark.parametrize("missing", [False, True])
def test_orphan_torn_last_line_or_missing_journal(missing):
    r = monthly.reserve("ask", 1)
    journal = r.path.with_suffix(".attempts.jsonl")
    if missing:
        journal.unlink()
    else:
        journal.write_text(json.dumps({"index": 0, "entry": {"status": "known", "cost_usd": .001, "reserved_usd": .01}})
                           + '\n{"index":1,"entry":')
    r.close()
    monthly.cleanup()
    e = entries()[0]
    assert e["status"] == "settled_journal"
    assert e["settle_reason"] == "process_gone"
    assert e["settled_krw"] == (1600 if missing else 2)
    assert bool(e.get("needs_review")) == missing


def test_old_month_cleanup_and_late_actual_is_idempotent(monkeypatch):
    monkeypatch.setattr(monthly, "now", lambda: datetime(2026, 11, 30, tzinfo=timezone.utc))
    r = monthly.reserve("review", 1, case_id="cs_12345678")
    r.close()
    monkeypatch.setattr(monthly, "now", lambda: datetime(2026, 12, 2, tzinfo=timezone.utc))
    monthly.cleanup()
    assert entries()[0]["status"] == "settled_journal"
    assert monthly.settle(r, {"cost_usd": .01})
    assert monthly.settle(r, {"cost_usd": .02})
    e = entries()[0]
    assert e["status"] == "settled_late" and e["journal_settled_krw"] == 0
    assert e["settled_krw"] == 16


def test_settlement_write_failure_preserves_journal_for_recovery(monkeypatch):
    r = monthly.reserve("ask", 1)
    ledger = budget.Budget(path=r.path, lock_handle=r.handle)
    with ledger.scope(), budget.use_prices({"llm": (1, 5)}), ledger.attempt("llm:law_judge", ["s", "p"]):
        budget.record_usage({"input_tokens": 100, "output_tokens": 10})
    original = monthly._write
    monkeypatch.setattr(monthly, "_write", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    assert not monthly.settle(r, ledger.snapshot())
    r.close()
    assert entries()[0]["status"] == "reserved"
    assert r.path.with_suffix(".attempts.jsonl").stat().st_size
    monkeypatch.setattr(monthly, "_write", original)
    monthly.cleanup()
    assert entries()[0]["settle_reason"] == "write_failed"


def test_corrupt_ledger_fails_closed_without_removal():
    r = monthly.reserve("ask", 1)
    r.close()
    path = next((config.data_dir() / "ledger").glob("????-??.json"))
    path.write_text("broken")
    with pytest.raises(mcp_setup.SetupError) as err:
        monthly.reserve("ask", 1)
    assert err.value.code == "ledger_unavailable"
    assert "지우면" in str(err.value)
    assert path.read_text() == "broken"


def test_lock_timeout_is_bounded(monkeypatch):
    from pp import filelock_util
    ticks = iter([0, 0, 5.1])
    monkeypatch.setattr(monthly.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(monthly.time, "sleep", lambda _: None)
    monkeypatch.setattr(filelock_util, "lock_file", lambda *a, **k: (_ for _ in ()).throw(BlockingIOError()))
    with pytest.raises(mcp_setup.SetupError) as err:
        monthly.reserve("ask", 1)
    assert err.value.code == "ledger_unavailable"


def test_readonly_status_and_setup_and_cli_never_lock_or_write(monkeypatch, capsys):
    r = monthly.reserve("ask", 1)
    r.close()
    files = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in (config.data_dir() / "ledger").rglob("*") if p.is_file()}
    monkeypatch.setattr(monthly, "_locked", lambda: pytest.fail("status must not lock"))
    result = monthly.status()
    assert result["schema"] == "pp.ledger_status/1" and len(result["open_reserved"]) == 1
    assert mcp_setup.check_setup()["ledger"] == result
    assert cli.main(["ledger", "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == result
    assert files == {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in files}


def test_manual_resolve_requires_terminal_and_confirmation(monkeypatch, capsys):
    r = monthly.reserve("ask", 1)
    r.path.with_suffix(".attempts.jsonl").unlink()
    r.close()
    monthly.cleanup()
    entry = entries()[0]
    args = ["ledger", "resolve", entry["entry_id"], "--amount", "7", "--reason", "Provider bill checked"]
    monkeypatch.setattr("sys.stdin", io.StringIO(entry["entry_id"] + "\n"))
    assert cli.main(args) == 2
    assert entries()[0]["needs_review"]
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    assert cli.main(args) == 0
    e = entries()[0]
    assert e["status"] == "settled_manual" and not e["needs_review"]
    assert e["manual"]["previous_settled_krw"] == 1600
    assert e["manual"]["amount_krw"] == e["settled_krw"] == 7


def test_deep_increment_only_and_spending_counts_even_after_failure():
    ledger = budget.Budget(path=config.data_dir() / "deep.json", account_deep=True)
    with pytest.raises(RuntimeError), ledger.scope(), budget.use_prices({"llm": (1000, 0)}):
        with ledger.attempt("llm:summary", "p"):
            budget.record_usage({"input_tokens": 100, "output_tokens": 0})
        raise RuntimeError("partial")
    assert entries()[0]["kind"] == "deep" and entries()[0]["settled_krw"] == 160
    with ledger.scope():
        pass
    assert len(entries()) == 1
    with ledger.scope(), budget.use_prices({"llm": (1000, 0)}), ledger.attempt("llm:summary", "p"):
        budget.record_usage({"input_tokens": 100, "output_tokens": 0})
    assert [(e["from_index"], e["to_index"]) for e in entries()] == [(0, 1), (1, 2)]
    assert monthly.cap_check(1)["month"]["settled"] == 320
    assert monthly.status()["this_month"]["out_of_ledger_krw"] == 320


def test_mock_never_touches_monthly_files_or_locks(monkeypatch):
    monkeypatch.setenv("PP_LLM_PROVIDER", "mock")
    monkeypatch.setattr(monthly, "_locked", lambda: pytest.fail("mock touched ledger"))
    assert monthly.reserve("ask", 10) is None
    assert monthly.cap_check(10) == {"mode": "mock_bypass"}
    assert monthly.status()["mode"] == "mock_bypass"
    with service._paid_run("ask", {"limits": budget.Limits()}) as ledger:
        assert ledger.path is None
    assert not (config.data_dir() / "ledger").exists()


def test_adopted_lock_is_not_opened_or_unlocked_by_budget(monkeypatch):
    from pp import filelock_util
    r = monthly.reserve("ask", 1)
    with monkeypatch.context() as patch:
        patch.setattr(filelock_util, "lock_file", lambda *a, **k: pytest.fail("adopted lock reacquired"))
        patch.setattr(filelock_util, "unlock_file", lambda *a, **k: pytest.fail("adopted lock released early"))
        with budget.Budget(path=r.path, lock_handle=r.handle).scope():
            pass
    assert not r.handle.closed
    finish(r)


def test_actual_ledger_lock_failure_recovers_with_write_failed(monkeypatch):
    from pp import filelock_util
    r = monthly.reserve("ask", 1)
    handle = monthly._private(config.data_dir() / "ledger" / "ledger.lock")
    filelock_util.lock_file(handle, nonblocking=True)
    try:
        with monkeypatch.context() as patch:
            ticks = iter([0, 0, 5.1])
            patch.setattr(monthly.time, "monotonic", lambda: next(ticks))
            patch.setattr(monthly.time, "sleep", lambda _: None)
            assert not monthly.settle(r, {"cost_usd": 0})
        assert entries()[0]["status"] == "reserved"
    finally:
        r.close()
        filelock_util.unlock_file(handle)
        handle.close()
    monthly.cleanup()
    assert entries()[0]["settle_reason"] == "write_failed"


def _paid_then_die(root, ready, release):
    os.environ["PP_DATA_DIR"] = root
    r = monthly.reserve("ask", 1)
    ledger = budget.Budget(path=r.path, lock_handle=r.handle)
    with ledger.scope(), budget.use_prices({"llm": (1, 5)}):
        with ledger.attempt("llm:law_judge", ["s", "p"]):
            budget.record_usage({"input_tokens": 100, "output_tokens": 10})
        with ledger.attempt("llm:law_judge", ["s", "p"]):
            ready.send(True)
            release.recv()  # killed with this usage-unknown call reserved


def test_process_death_settles_actual_and_unknown_from_journal():
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    release, waiting = ctx.Pipe()
    process = ctx.Process(target=_paid_then_die, args=(str(config.data_dir()), child, waiting))
    process.start()
    try:
        assert parent.poll(15) and parent.recv()
        process.terminate()
        process.join(10)
        from pp.jobs import Jobs
        jobs = Jobs()  # startup recovery, not only explicit cleanup
        jobs.close()
        e = entries()[0]
        assert e["status"] == "settled_journal" and e["unknown_calls"] == 1
        expected = .00015 + budget.call_reservation("law_judge", ["s", "p"], (1, 5))
        assert e["settled_krw"] == monthly.krw(expected, 1600)
    finally:
        if process.is_alive():
            process.terminate()
        process.join(10)


def test_torn_utf8_final_line_is_discarded():
    r = monthly.reserve("ask", 1)
    r.path.with_suffix(".attempts.jsonl").write_bytes(b'{"index":0,"entry":"\xe3\x81')
    r.close()
    monthly.cleanup()
    assert entries()[0]["settled_krw"] == 0


def test_interior_journal_corruption_fails_closed():
    r = monthly.reserve("ask", 1)
    r.path.with_suffix(".attempts.jsonl").write_bytes(b'broken\n{"index":0}\n')
    r.close()
    with pytest.raises(mcp_setup.SetupError) as err:
        monthly.reserve("ask", 1)
    assert err.value.code == "ledger_unavailable"
    assert entries()[0]["status"] == "reserved"


def test_deep_journal_identity_does_not_disclose_local_path():
    ledger = budget.Budget(path=config.data_dir() / "sensitive-local-name.json", account_deep=True)
    with ledger.scope(), budget.use_prices({"llm": (1, 0)}), ledger.attempt("llm:summary", "p"):
        budget.record_usage({"input_tokens": 1, "output_tokens": 0})
    encoded = json.dumps(entries())
    assert "sensitive-local-name" not in encoded and str(config.data_dir()) not in encoded


def test_case_cost_copy_and_pending_runs_reconcile_after_recovery():
    from pp import case
    from test_egm_mock_e2e import POLICY, PUBLIC
    cid, version = case.create(POLICY, PUBLIC)
    r = monthly.reserve("review", 1, case_id=cid)
    with case.locked(cid) as record:
        record.data["pending_runs"].append({"run_id": r.run_id, "kind": "review", "version_id": version})
    assert case.load(cid)["cost"]["reserved_krw"] == 1600
    r.close()
    monthly.cleanup()
    recovered = case.load(cid)
    assert recovered["pending_runs"] == []
    assert recovered["cost"] == {"settled_krw": 0, "reserved_krw": 0}


def test_corrupt_ledger_does_not_disable_free_case_access():
    from pp import case
    from test_egm_mock_e2e import POLICY, PUBLIC
    cid, version = case.create(POLICY, PUBLIC)
    r = monthly.reserve("review", 1, case_id=cid)
    r.close()
    next((config.data_dir() / "ledger").glob("????-??.json")).write_text("broken")
    assert case.load(version)["text"] == POLICY


def test_failed_budget_reload_never_zeroes_an_existing_paid_journal():
    r = monthly.reserve("ask", 1)
    ledger = budget.Budget(path=r.path, lock_handle=r.handle)
    with ledger.scope(), budget.use_prices({"llm": (1, 5)}), ledger.attempt("llm:law_judge", ["s", "p"]):
        budget.record_usage({"input_tokens": 100, "output_tokens": 100})
    with r.path.with_suffix(".attempts.jsonl").open("a") as journal:
        journal.write('{"index":')
    with pytest.raises(budget.BudgetExceeded):
        with service._paid_run("ask", {"limits": budget.Limits()}, reservation=r):
            pytest.fail("corrupt journal must not resume")
    assert entries()[0]["status"] == "reserved"
    monthly.cleanup()
    assert entries()[0]["settled_krw"] == 1


def test_estimate_rounds_expected_cost_but_ceil_reservation():
    quote = monthly.quote({"estimated_cost_usd": {"low": 0, "mid": .0001, "high": .0001}}, .0001)
    assert quote["estimated_cost_krw"] == {"mid": 0, "high": 1}
    assert quote["reservation_krw"] == 1
