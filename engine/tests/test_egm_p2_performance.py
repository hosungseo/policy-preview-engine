"""§11-11 fsync measurement with 3,000 judgments and 200 reasons, fake latency."""
import json
import threading
import time

from pp import budget


def test_fsync_overhead_3200_fake_calls(tmp_path, monkeypatch, capsys):
    original = budget.os.fsync
    timings = []
    lock = threading.Lock()
    def measured(fd):
        start = time.perf_counter()
        original(fd)
        with lock:
            timings.append(time.perf_counter() - start)
    monkeypatch.setattr(budget.os, "fsync", measured)
    ledger = budget.Budget(budget.Limits(max_cost_usd=None), tmp_path / "budget.json")
    summary_writes = []
    save_summary = ledger._summary
    def summary():
        summary_writes.append(1)
        save_summary()
    monkeypatch.setattr(ledger, "_summary", summary)
    start = time.perf_counter()
    with ledger.scope(), budget.use_prices({"jev": (.042, 0), "llm": (1, 5)}), budget.ThreadPoolExecutor(max_workers=8) as pool:
        def call(index):
            role = "jev:judgment" if index < 3000 else "llm:react"
            with budget.attempt(role, ["가상 프로필", "가상 공고"]):
                time.sleep(.006)
                budget.record_usage({"input_tokens": 100, "output_tokens": 100})
        list(pool.map(call, range(3200)))
    elapsed = time.perf_counter() - start
    seconds = sum(timings)
    report = dict(calls=3200, elapsed_seconds=elapsed, fsync_seconds=seconds,
                  fsync_overhead_percent=seconds / elapsed * 100, fsync_calls=len(timings),
                  summary_writes=len(summary_writes), summary_batched=True,
                  transport="fake, 6ms latency, concurrency 8")
    # Each reservation and receipt stays durable, even when the measured cost exceeds 5%.
    assert ledger.snapshot()["calls"] == 3200
    assert len(timings) >= 6400
    assert summary_writes == [1]
    with capsys.disabled():
        print("P2_FSYNC_MEASUREMENT=" + json.dumps(report))
