"""P2 shared call bounds and offline public entry points."""
import asyncio
import json
import math
import threading
import time

import pytest
from fastapi.testclient import TestClient

from pp import api, budget, case, cli, config, llm, mcp_setup, monthly, prompts, review_experience, service
from pp.jobs import Jobs
from test_egm_mock_e2e import POLICY, PUBLIC
from test_monthly import entries, isolated  # noqa: F401


@pytest.mark.parametrize("task,cap", [("review_lens", 3000), ("law_extract", 2000), ("law_judge", 1000), ("react", 1024), ("reader_answer", 512), ("summary", 16384)])
def test_task_caps_match_transport_reservation_and_checks(monkeypatch, task, cap):
    requests = []
    class Response:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def read(self):
            return json.dumps({"stop_reason":"end_turn", "content": [{"type": "text", "text": "{}"}], "usage": {"input_tokens": 10, "output_tokens": 1}}).encode()
    def fake(request, **kwargs):
        requests.append(json.loads(request.data))
        return Response()
    monkeypatch.setattr(service, "_anthropic_open", fake)
    ledger = budget.Budget()
    with ledger.scope(), budget.use_prices({"llm": (1, 5)}), llm.use_transport(service._api_transport(service.Credentials()), provider_name="fake"):
        assert llm.complete_json(task, "system", "문안", model="fake") == {}
        expected = budget.call_reservation(task, ["system", "문안"], (1, 5))
        assert ledger.entries[0]["reserved_usd"] == expected
        assert budget.output_limit() == cap
        with pytest.raises(budget.BudgetExceeded):
            budget.check_output("x" * (cap * 4 + 1))
    assert requests[0]["max_tokens"] == cap


def test_provider_over_cap_is_charged_and_blocks_future_reservations(monkeypatch):
    monkeypatch.setenv("PP_MONTHLY_CAP_KRW", "10")
    with pytest.raises(budget.BudgetExceeded):
        with service._paid_run("law_check", {"case_id": "cs_12345678", "limits": budget.Limits(max_cost_usd=.001)}) as ledger:
            with budget.use_prices({"llm": (0, 1)}), ledger.attempt("llm:law_judge", ["s", "p"]):
                budget.record_usage({"input_tokens": 0, "output_tokens": 100000})
    assert entries()[0]["kind"] == "law_check"
    assert entries()[0]["settled_krw"] == 160 > entries()[0]["reserved_krw"]
    with pytest.raises(mcp_setup.SetupError) as err:
        monthly.reserve("ask", .001)
    assert err.value.code == "monthly_cap_reached"


def test_review_quote_uses_numbered_masked_payload_and_shared_bounds():
    with budget.use_prices({"llm": (1, 5)}):
        quote, settings = review_experience.estimate(POLICY, public_check=PUBLIC)
    masked, _, _ = review_experience.pii_mask.mask("\n".join(r["n"] + "|" + r["text"] for r in review_experience.lines.split(POLICY)))
    costs = [budget.call_reservation("review_lens", [system + review_experience.public_rules.SYSTEM_RULES_REVIEW, prompt], (1, 5), limits=service.normalize_limits(settings["limits"]))
             for system, prompt in [prompts.review_lens(l, masked) for l in settings["lenses"]]]
    high = math.ceil((sum(costs) + 2 * max(costs)) * 10000) / 10000
    assert quote["estimated_cost_usd"]["high"] == high
    assert settings["limits"]["max_cost_usd"] == high
    assert quote["reservation_krw"] == monthly.krw(high, 1600)


def test_estimates_read_only_and_cap_changes_invalidate_plan(monkeypatch):
    jobs = Jobs()
    try:
        quote = jobs.estimate(POLICY, limits={"max_cost_usd": .2})
        assert quote["reservation_krw"] == 320
        assert quote["cap_check"]["month"]["this"] == 320
        assert not (config.data_dir() / "ledger").exists()
        monkeypatch.setenv("PP_CASE_CAP_KRW", "9000")
        with pytest.raises(service.RequestError):
            jobs.start_planned(plan_id=quote["plan_id"])
        monkeypatch.setattr(monthly, "status", lambda: pytest.fail("service estimate must not read ledger"))
        assert service.estimate(POLICY)["estimated_cost_usd"]["mid"] >= 0
    finally:
        jobs.close()


def fake_run(monkeypatch):
    def execute(*args, **kwargs):
        with budget.attempt("llm:react", ["system", "policy"]):
            budget.record_usage({"input_tokens": 100, "output_tokens": 100})
        return {"warnings": [], "budget": budget.current().snapshot()}
    monkeypatch.setattr(service, "_run_policy", execute)
    monkeypatch.setattr(mcp_setup, "preflight", lambda *a, **k: None)


@pytest.mark.parametrize("path", ["mcp_planned", "legacy_internal", "http", "cli"])
def test_four_public_paths_reserve_once(monkeypatch, tmp_path, path):
    fake_run(monkeypatch)
    if path == "cli":
        text = tmp_path / "policy.txt"
        text.write_text(POLICY)
        assert cli.main(["run", str(text), "--sample", "2"]) == 0
    elif path == "http":
        with TestClient(api.create_app()) as client:
            reply = client.post("/runs", json={"policy_text": POLICY, "sample": 2})
            assert reply.status_code == 202
            run_id = reply.json()["id"]
            wait(lambda: client.get("/runs/" + run_id).json())
    else:
        from pp.mcp import create_server
        jobs = Jobs()
        server = create_server(jobs)
        async def run():
            args = {"policy_text": POLICY, "sample": 2}
            if path == "mcp_planned":
                plan = (await server.call_tool("estimate", args)).structuredContent
                args = {"plan_id": plan["plan_id"]}
            first = (jobs.start_planned(**args) if path == "legacy_internal" else
                     (await server.call_tool("start_run", args)).structuredContent)
            assert first["status"] == "queued", first
            if path == "mcp_planned":
                again = (await server.call_tool("start_run", args)).structuredContent
                assert again["id"] == first["id"]
            return first["id"]
        try:
            run_id = asyncio.run(run())
            wait(lambda: jobs.get(run_id))
            assert not jobs._run_locks
        finally:
            jobs.close()
    assert len(entries()) == 1
    assert entries()[0]["status"] == "settled"
    assert entries()[0]["reserved_krw"] == 16000
    assert entries()[0]["settled_krw"] == 1


def wait(get):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = get()
        if result["status"] in {"completed", "failed"}:
            assert result["status"] == "completed", result
            return result
        time.sleep(.01)
    pytest.fail("run timed out")


def test_enqueue_failure_refunds_and_unbinds(monkeypatch):
    fake_run(monkeypatch)
    jobs = Jobs()
    try:
        quote = jobs.estimate(POLICY)
        monkeypatch.setattr(jobs._pool, "submit", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("queue closed")))
        with pytest.raises(RuntimeError):
            jobs.start_planned(plan_id=quote["plan_id"])
        assert not jobs._run_locks and not jobs._runs
        assert jobs._plans.items[quote["plan_id"]]["run_id"] is None
        assert entries()[0]["settled_krw"] == 0
        assert entries()[0]["settle_reason"] == "enqueue_failed"
    finally:
        jobs.close()


@pytest.mark.parametrize("concurrency", [1, 8])
def test_second_round_three_versions_complete_with_refunds(monkeypatch, concurrency):
    # Exercise the accounting boundary directly; public execution separately requires a key.
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    cid, version = case.create(POLICY, PUBLIC)
    totals = []
    for round_number in range(3):
        quote, settings = review_experience.estimate(from_id=version, limits={"max_concurrency": concurrency})
        counts, lock = {}, threading.Lock()
        raw = case.load(version)
        numbered = "\n".join(row["n"] + "|" + row["text"] for row in raw["lines"])
        masked, _, _ = review_experience.pii_mask.mask(numbered)
        payloads = [prompts.review_lens(l, masked) for l in settings["lenses"]]
        retry_prompts = {p for _, p in payloads[:2]}
        def fake(task, system, prompt, model, timeout):
            # Use the full task output allowance and byte bound, including failed responses.
            tokens = len(json.dumps([system, prompt], ensure_ascii=False).encode()) + 1024
            budget.record_usage({"input_tokens": tokens, "output_tokens": 3000})
            with lock:
                counts[prompt] = counts.get(prompt, 0) + 1
                retry = prompt in retry_prompts and counts[prompt] == 1
            return "bad JSON" if retry else "{}"
        with service._paid_run("review", {"case_id": cid, "limits": service.normalize_limits(settings["limits"])}) as ledger:
            with llm.use_transport(fake, system_rules=review_experience.public_rules.SYSTEM_RULES_REVIEW, provider_name="fake"), budget.ThreadPoolExecutor(max_workers=concurrency) as pool:
                assert list(pool.map(lambda p: llm.complete_json("review_lens", *p, model="fake", retries=1), payloads)) == [{}] * 5
            assert ledger.snapshot()["calls"] == 7
        entry = entries()[-1]
        assert entry["status"] == "settled"
        assert entry["settled_krw"] <= entry["reserved_krw"]
        totals.append((entry["reserved_krw"], entry["settled_krw"]))
        if round_number < 2:
            with case.locked(cid) as record:
                artifact = record.add_version(raw["text"] + "\n□ 신청 방법" if round_number == 0 else raw["text"] + "\n□ 문의 안내", parent_id=version)
                version = artifact["id"]
    status = monthly.status()["this_month"]
    assert status["settled_krw"] == sum(s for _, s in totals)
    assert sum(r - s for r, s in totals) == sum(r for r, _ in totals) - status["settled_krw"]
    jobs = Jobs()
    try:
        quote = jobs.estimate(kind="review", from_id=version)
        with pytest.raises(mcp_setup.SetupError) as err:
            jobs.start_planned(plan_id=quote["plan_id"])
        assert err.value.code == "missing_model_key"
    finally:
        jobs.close()


def test_no_manual_resolution_mcp_tool():
    from pp.mcp import create_server
    jobs = Jobs()
    try:
        names = [t.name for t in asyncio.run(create_server(jobs).list_tools())]
        assert not any("resolve" in name or "ledger" in name for name in names)
    finally:
        jobs.close()


def test_public_solar_consent_error_remains_actionable():
    from pp import jev
    result = mcp_setup.error_payload(jev.JevError("HTTP 403 model_opt_in_required: provider detail"))
    assert result["code"] == "model_opt_in_required"
    assert "Upstage 콘솔에서 Solar 베타 약관에 동의하세요" in result["next_action"]
    assert "provider detail" not in json.dumps(result)


def test_cli_solar_consent_error_remains_actionable(monkeypatch, tmp_path, capsys):
    from pp import jev
    fake_run(monkeypatch)
    def fail(*args, **kwargs):
        raise jev.JevError("HTTP 403 model_opt_in_required: provider detail")
    monkeypatch.setattr(service, "_run_policy", fail)
    text = tmp_path / "public.txt"
    text.write_text(POLICY)
    assert cli.main(["run", str(text)]) == 2
    captured = capsys.readouterr()
    assert "Upstage 콘솔에서 Solar 베타 약관에 동의하세요" in captured.err
    assert "provider detail" not in captured.err


@pytest.mark.parametrize("route", ["pipeline", "compare", "series"])
def test_deep_entry_points_record_deltas_on_failure(persona_db, monkeypatch, tmp_path, route):
    from pp import compare, pipeline, series
    def pay_then_fail(*args, **kwargs):
        with budget.attempt("jev:deep", ["synthetic", "policy"]):
            budget.record_usage({"input_tokens": 100, "output_tokens": 0})
        raise RuntimeError("partial deep run")
    if route == "pipeline":
        policy = tmp_path / "policy.json"
        policy.write_text(json.dumps({"id": "deep", "title": "가상", "text": POLICY, "kind": "가상"}))
        job = pipeline.Run(policy, run_dir=tmp_path / "deep-run")
        monkeypatch.setattr(job, "_run", pay_then_fail)
        run = job.run
    elif route == "series":
        from test_series import _series
        monkeypatch.setenv("PP_RUNS_DIR", str(tmp_path / "runs"))
        job = series.SeriesRun(_series(tmp_path))
        monkeypatch.setattr(job, "stage_tenure", pay_then_fail)
        run = job.run
    else:
        parent = tmp_path / "parent"
        parent.mkdir()
        (parent / "policy.json").write_text(json.dumps({"id": "deep", "text": POLICY}))
        (parent / "personas.json").write_text(json.dumps([{"uuid": "synthetic"}]))
        (parent / "meta.json").write_text('{}')
        revised = tmp_path / "revised.json"
        revised.write_text(json.dumps({"id": "deep", "text": POLICY + "\n신청 안내"}))
        monkeypatch.setattr(compare.react, "run_reactions", pay_then_fail)
        run = lambda: compare.compare_runs(parent, revised, tmp_path / "comparison", question="가상 질문", repeats=2)
    with pytest.raises(RuntimeError, match="partial deep"), budget.use_prices({"jev": (.042, 0)}):
        run()
    assert entries()[0]["kind"] == "deep"
    assert entries()[0]["from_index"] == 0 and entries()[0]["to_index"] == 1
    assert entries()[0]["settled_krw"] == 1


def test_http_cap_rejection_is_actionable(monkeypatch):
    fake_run(monkeypatch)
    monkeypatch.setenv("PP_MONTHLY_CAP_KRW", "15999")
    with TestClient(api.create_app()) as client:
        reply = client.post("/runs", json={"policy_text": POLICY, "sample": 2})
        assert reply.status_code == 400
        assert "16,000" in reply.json()["detail"] and "다음 달 시작" in reply.json()["detail"]
    assert not entries()


def test_settlement_failure_is_visible_in_completed_result(monkeypatch):
    fake_run(monkeypatch)
    monkeypatch.setattr(monthly, "settle", lambda *a, **k: False)
    result = service.run_policy(POLICY)
    assert result["budget"]["settlement_warning"] in result["warnings"]
    assert entries()[0]["status"] == "reserved"


def test_quote_card_uses_configured_rate_and_shows_both_caps(monkeypatch):
    monkeypatch.setenv("PP_KRW_PER_USD", "2000")
    jobs = Jobs()
    try:
        quote = jobs.estimate(kind="review", policy_text=POLICY, public_check=PUBLIC)
        text = quote["summary"]["text"]
        assert f"예약 {quote['reservation_krw']}원" in text
        assert "이번 건" in text and "이번 달" in text
    finally:
        jobs.close()


def test_review_at_call_cap_preserves_partial_findings(monkeypatch):
    monkeypatch.setenv("PP_LLM_PROVIDER", "mock")
    jobs = Jobs()
    try:
        quote = jobs.estimate(kind="review", policy_text=POLICY, public_check=PUBLIC, limits={"max_calls": 1})
        started = jobs.start_planned(plan_id=quote["plan_id"])
        completed = wait(lambda: jobs.get(started["id"]))
        result = completed["result"]
        assert result["status"] == "incomplete" and not result["full_pass"]
        assert result["findings"]
        assert result["budget"]["calls"] == 1
        assert any(lens["status"] == "stopped_at_cap" for lens in result["lenses"])
        assert not (config.data_dir() / "ledger").exists()
    finally:
        jobs.close()


def test_fake_price_context_is_shared_by_quote_and_execution():
    rates = {"llm": (2, 3), "jev": (.01, 0)}
    with budget.use_prices(rates):
        quote, settings = review_experience.estimate(POLICY, public_check=PUBLIC)
        with service._paid_run("review", {"limits": settings["limits"]}) as ledger:
            with ledger.attempt("llm:review_lens", ["system", "policy"]):
                budget.record_usage({"input_tokens": 100, "output_tokens": 100})
    assert ledger.snapshot()["cost_usd"] == pytest.approx(.0005)
    assert ledger.entries[0]["reserved_usd"] == budget.call_reservation("review_lens", ["system", "policy"], rates["llm"])
