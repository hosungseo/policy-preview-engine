"""P2 shared call bounds and offline public entry points."""
import asyncio
import json
import math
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
            return json.dumps({"content": [{"type": "text", "text": "{}"}], "usage": {"input_tokens": 10, "output_tokens": 1}}).encode()
    def fake(request, **kwargs):
        requests.append(json.loads(request.data))
        return Response()
    monkeypatch.setattr(service.urllib.request, "urlopen", fake)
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
    costs = [budget.call_reservation("review_lens", list(prompts.review_lens(l, masked)), (1, 5), limits=service.normalize_limits(settings["limits"])) for l in settings["lenses"]]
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


@pytest.mark.parametrize("path", ["mcp_planned", "mcp_direct", "http", "cli"])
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
            first = (await server.call_tool("start_run", args)).structuredContent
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
    # Exercise the accounting boundary directly: public real review remains disabled until P3.
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    cid, version = case.create(POLICY, PUBLIC)
    totals = []
    def fake(task, system, prompt, model, timeout):
        budget.record_usage({"input_tokens": 100, "output_tokens": 100})
        return "{}"
    for round_number in range(3):
        quote, settings = review_experience.estimate(from_id=version, limits={"max_concurrency": concurrency})
        with service._paid_run("review", {"case_id": cid, "limits": service.normalize_limits(settings["limits"])}) as ledger:
            with llm.use_transport(fake, provider_name="fake"), budget.ThreadPoolExecutor(max_workers=concurrency) as pool:
                payloads = [prompts.review_lens(l, POLICY) for l in settings["lenses"]]
                assert list(pool.map(lambda p: llm.complete_json("review_lens", *p, model="fake", retries=1), payloads)) == [{}] * 5
            assert ledger.snapshot()["calls"] == 5
        entry = entries()[-1]
        assert entry["status"] == "settled"
        assert entry["settled_krw"] <= entry["reserved_krw"]
        totals.append((entry["reserved_krw"], entry["settled_krw"]))
        if round_number < 2:
            with case.locked(cid) as record:
                artifact = record.add_version(version, POLICY, [], None)
                version = artifact["id"]
    status = monthly.status()["this_month"]
    assert status["settled_krw"] == sum(s for _, s in totals)
    assert sum(r - s for r, s in totals) == sum(r for r, _ in totals) - status["settled_krw"]
    jobs = Jobs()
    try:
        quote = jobs.estimate(kind="review", from_id=version)
        with pytest.raises(mcp_setup.SetupError) as err:
            jobs.start_planned(plan_id=quote["plan_id"])
        assert err.value.code == "feature_disabled"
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
