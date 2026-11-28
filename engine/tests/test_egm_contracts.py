"""P1 safety boundaries and persistence guarantees beyond the stdio happy path."""
from copy import deepcopy
import json
import os
from pathlib import Path
import stat
import time

import pytest

from pp import case, fixes, intent_check, lines, mcp_copy, mcp_setup, pii_mask, prompts, review_lenses, run_progress, service
from pp.jobs import Jobs
from test_egm_mock_e2e import POLICY, PUBLIC, offline_env  # noqa: F401


def finish(jobs, started):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        state = jobs.get(started["id"])
        if state["status"] in {"completed", "failed"}:
            assert state["status"] == "completed", state
            assert state["result"]["budget"]["cost_usd"] == 0
            return state["result"]
        time.sleep(.01)
    pytest.fail("review did not finish")


def test_same_version_plans_recheck_under_case_lock_and_survive_restart(offline_env):
    case_id, version_id = case.create(POLICY, PUBLIC)
    jobs = Jobs()
    try:
        plans = [jobs.estimate(kind="review", from_id=version_id) for _ in range(2)]
        started = jobs.start_planned(plan_id=plans[0]["plan_id"])
        assert jobs.start_planned(plan_id=plans[0]["plan_id"])["id"] == started["id"]
        with pytest.raises(mcp_setup.SetupError, match="상한") as caught:
            jobs.start_planned(plan_id=plans[1]["plan_id"])
        assert caught.value.code == "review_limit"
        result = finish(jobs, started)
        assert case.load(case_id)["pending_runs"] == []
        paths = list(case.folder(case_id).glob("*.json"))
        before = {p: p.read_bytes() for p in paths if p.name != "case.json"}
        assert jobs.get(version_id)["result"]["text"] == POLICY
    finally:
        jobs.close()
    jobs = Jobs()
    try:
        assert jobs.get(result["id"])["result"]["id"] == result["id"]
        for path, content in before.items():
            assert path.read_bytes() == content
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
    finally:
        jobs.close()


def test_redo_rebuilds_exact_sibling_and_keeps_confirmation(offline_env):
    jobs = Jobs()
    try:
        result = finish(jobs, jobs.start_planned(plan_id=jobs.estimate(POLICY, kind="review", public_check=PUBLIC)["plan_id"]))
        ready = [f for f in result["findings"] if f["fix_status"] == "ready"]
        edited = POLICY.replace("18:00", "17:30")
        first = jobs.apply_fixes(result["id"], accept=[f["number"] for f in ready], edited_text=edited, public_check=PUBLIC)
        redo = jobs.apply_fixes(result["id"], accept=[ready[0]["number"]], redo_from=first["id"])
        fix = ready[0]["fix"]
        assert redo["text"] == edited.replace(fix["from_quote"], fix["to"])
        assert len(redo["changes"][0]["to_lines"]) == 1
        assert redo["parent_id"] == first["parent_id"]
        with case.locked(redo["id"]) as record:
            assert record.confirmations(redo["id"]) == PUBLIC
    finally:
        jobs.close()


@pytest.mark.parametrize("value,label", [("901231-1234567", "등록번호"), ("010.1234.5678", "휴대전화"),
    ("local@example.org", "이메일"), ("국민은행 123-456-789012", "계좌"),
    ("123가4567", "차량번호"), ("101동 202호", "상세주소"), ("홍*동", "이름")])
def test_masking_is_reversible_and_does_not_change_lines(value, label):
    original = f"안내 {value}\n문의 {value}"
    masked, counts, mapping = pii_mask.mask(original)
    assert counts == {label: 1}
    assert len(masked.splitlines()) == 2
    assert pii_mask.restore(masked, mapping) == original
    assert value not in masked
    assert pii_mask.mask(original) == (masked, counts, mapping)


def test_public_contacts_are_not_masked():
    original = "02-123-4567 1588-1234 public@city.go.kr admin@korea.kr 도로명 15"
    assert pii_mask.mask(original) == (original, {}, {})


def test_lines_keep_blank_lines_and_structural_value_headings():
    text = "□ 월 이용료 50,000원\n\n○ 신청 방법\n신청서를 창구에 제출합니다.\n\n"
    result = lines.split(text)
    assert [r["n"] for r in result] == ["L001", "L002", "L003"]
    assert result[0]["kind"] == "heading1"
    assert not lines.allowed_new_heading(result[0]["text"])
    assert lines.allowed_new_heading(result[1]["text"])
    assert lines.render(result) == text.rstrip("\n") + "\n" * 1


@pytest.mark.parametrize("category,before,after", [("date", "2026. 12. 1.", "2026년 12월 2일"),
    ("time", "17:30", "18:00"), ("money", "50,000원", "6만 원")])
def test_intent_detects_changed_core_values(category, before, after):
    result = intent_check.compare(f"접수 안내 값은 {before}입니다.", f"접수 안내 값은 {after}입니다.")
    assert result["open_blocks"] == 1
    assert result["items"][0]["category"] == category
    assert result["categories"][category]["result"] == "changed"


def test_unpublished_value_requires_department_confirmation(offline_env):
    case_id, version_id = case.create(POLICY, PUBLIC)
    with case.locked(case_id) as record:
        version = record.add_version(POLICY.replace("18:00", "19:00"), parent_id=version_id, public_check=PUBLIC)
        intent = fixes.add_intent(record, version)
    item = intent["items"][0]
    assert item["allowed_release"] == ["dept_confirmed"]
    with pytest.raises(mcp_setup.SetupError) as caught:
        fixes.check_intent(version["id"], [dict(item_id=item["item_id"], kind="intended", reason="새 시각으로 변경한 이유")])
    assert caught.value.code == "release_rejected"


def test_error_and_progress_contracts():
    for code in mcp_copy.EGM_ERRORS:
        assert code in mcp_setup.GUIDANCE and code in mcp_copy.ERRORS
        assert mcp_setup.SetupError(code).code == code
    assert mcp_setup.SetupError("not_registered").code == "internal_error"
    assert mcp_setup.error_payload(KeyError("sensitive-value"))["code"] == "internal_error"
    for kind, stages in run_progress.STAGES_BY_KIND.items():
        for stage in stages:
            state = run_progress.snapshot(dict(kind=kind, status="running", stage=stage), None)
            assert state["stage_label"] and state["progress"]["total_stages"] == len(stages)


def test_review_preflight_needs_no_panel_and_real_execution_stays_closed(offline_env, monkeypatch):
    monkeypatch.delenv("PP_LLM_PROVIDER")
    monkeypatch.setattr(mcp_setup, "panel_ready", lambda: False)
    # Request-local fake credential never enters a plan or artifact.
    mcp_setup.preflight(service.Credentials("test-credential"), kind="review")
    with pytest.raises(mcp_setup.SetupError) as caught:
        mcp_setup.preflight(service.Credentials("test-credential"), kind="ask")
    assert caught.value.code == "panel_not_ready"
    jobs = Jobs()
    try:
        quote = jobs.estimate(POLICY, kind="review", public_check=PUBLIC)
        with pytest.raises(mcp_setup.SetupError) as caught:
            jobs.start_planned(plan_id=quote["plan_id"])
        assert caught.value.code == "feature_disabled"
        assert not (Path(os.environ["PP_DATA_DIR"]) / "ledger").exists()
    finally:
        jobs.close()


def test_review_plans_reject_ask_overrides_and_mode_changes(offline_env, monkeypatch):
    jobs = Jobs()
    try:
        quote = jobs.estimate(POLICY, kind="review", public_check=PUBLIC)
        with pytest.raises(mcp_setup.SetupError) as caught:
            jobs.start_planned(plan_id=quote["plan_id"], sample=10)
        assert caught.value.code == "input_rejected"
        monkeypatch.delenv("PP_LLM_PROVIDER")
        with pytest.raises(mcp_setup.SetupError) as caught:
            jobs.start_planned(plan_id=quote["plan_id"])
        assert caught.value.code == "input_rejected"
    finally:
        jobs.close()


def test_context_boundary_and_independent_fixes_are_not_merged():
    masked = "L001|접수 금액 50,000원, 마감 17:30"
    for lens in review_lenses.LENSES:
        system, prompt = prompts.review_lens(lens, masked)
        assert masked in prompt and "cs_" not in prompt
        assert "이전 지적 표식" not in system + prompt
    a = dict(fix=dict(op="replace", line="L001", from_quote="50,000원", to="60,000원"), spans=[dict(quote="접수 금액")])
    b = deepcopy(a)
    b["fix"].update(from_quote="17:30", to="18:00")
    assert not review_lenses._same_target(a, b)
    assert review_lenses.fix_status(a["fix"], [dict(n="L001", text=masked.split("|", 1)[1])]) == "policy_change"


@pytest.mark.parametrize("same_quote,expected", [(True, 1), (False, 2)])
def test_merging_requires_same_quote_when_there_is_no_block_code(offline_env, monkeypatch, same_quote, expected):
    from pp import llm, mock  # noqa: F401 (register shipped handlers first)
    text = "신청서는 창구에 제출하여 주시기 바랍니다."
    finding = dict(severity="fix", code=None, spans=[dict(start="L001", end="L001", quote=text)],
                   problem="모의 지적입니다.", reason="창구 안내입니다.",
                   fix=dict(op="replace", line="L001", from_quote="제출하여 주시기 바랍니다", to="제출해 주세요"))

    def handler(system, prompt):
        if "관점:citizen" in prompt:
            return {"findings": [deepcopy(finding)]}
        if "관점:plain" in prompt:
            other = deepcopy(finding)
            if not same_quote:
                other["spans"][0]["quote"] = "창구에 제출하여"
            return {"findings": [other]}
        return {"findings": []}

    monkeypatch.setitem(llm.MOCK, "review_lens", handler)
    result = review_lenses.run(dict(lines=lines.split(text)), list(review_lenses.LENSES), service.normalize_limits())
    assert len(result["findings"]) == expected
    assert result["merged"] == 2 - expected
