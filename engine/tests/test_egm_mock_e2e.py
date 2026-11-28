"""P1 contract: real stdio MCP, no keys, no sockets and no monthly ledger."""
import asyncio
from collections import Counter
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from pp import budget, mcp_setup, numbers_copy
from pp.jobs import Jobs

PUBLIC = dict(text_status="fictional", no_unannounced_decision=True,
              no_personal_data=True, i_confirm_public=False)
POLICY = ("가상 주차장 정기권 접수 안내\n"
          "접수 마감은 2026. 12. 1. 17:30입니다.\n"
          "신청서는 창구에 제출하여 주시기 바랍니다.\n"
          "월 이용료는 50,000원입니다.\n"
          "문의는 안내 창구에서 받습니다.\n"
          "접수 마감 시각은 18:00입니다.\n"
          "휴대전화 010-1234-5678")


@pytest.fixture
def offline_env(tmp_path, monkeypatch):
    for name in list(os.environ):
        if "API_KEY" in name or name in {"PP_LAW_CHECK_DIR", "PP_EGM_LAWCHECK", "PP_SAFETY_GATE"}:
            monkeypatch.delenv(name, raising=False)
    for name, value in {"PP_LLM_PROVIDER": "mock", "PP_JEV_PROVIDER": "mock",
                        "PP_DATA_DIR": str(tmp_path / "data"), "HOME": str(tmp_path),
                        "CLAUDE_CONFIG_DIR": str(tmp_path / "claude"),
                        "CODEX_HOME": str(tmp_path / "codex")}.items():
        monkeypatch.setenv(name, value)
    script = tmp_path / "offline_mcp.py"
    script.write_text(
        "import socket\n"
        "def forbidden(*a, **kw): raise AssertionError('network forbidden')\n"
        "socket.create_connection = forbidden\nsocket.socket.connect = forbidden\n"
        "from pp import service\nservice._api_transport = forbidden\n"
        "from pp.mcp import main\nmain()\n")
    return script


@asynccontextmanager
async def connection(script):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    params = StdioServerParameters(command=sys.executable, args=[str(script)], env=dict(os.environ))
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            yield session


async def call(session, name, args=None, code=None, summary=True):
    response = await session.call_tool(name, args or {})
    data = response.structuredContent
    if code:
        assert response.isError and data["code"] == code, data
    else:
        assert not response.isError, data
        if summary and data.get("kind") == "review":
            assert "summary" in data, data
        if summary and "summary" in data:
            text = data["summary"]["text"]
            if name == "check_setup":
                assert text.startswith("설정 확인이며 분석 결과가 아닙니다."), text
            else:
                assert text.startswith(mcp_setup.TRIAL_NOTICE), text
            assert text.splitlines()[-1].startswith("다음 할 일:"), text
            assert not numbers_copy.violations(text), numbers_copy.violations(text)
    return data


async def review(session, **args):
    quote = await call(session, "estimate", dict(kind="review", **args))
    started = await call(session, "start_run", {"plan_id": quote["plan_id"]})
    async with asyncio.timeout(20):
        while True:
            state = await call(session, "get_run", {"id": started["id"], "view": "full"})
            if state["status"] in {"completed", "failed"}:
                assert state["status"] == "completed", state
                return state["result"]
            await asyncio.sleep(.01)


def test_p7_law_fixture_bridge_stdio(offline_env, monkeypatch, tmp_path):
    from pathlib import Path
    from pp import law_check
    monkeypatch.setenv('PP_EGM_LAWCHECK', '1')
    monkeypatch.setenv('PP_SAFETY_GATE', 'block')
    fixture = Path(__file__).parent / 'fixtures/law_check'
    async def scenario():
        async with connection(offline_env) as session:
            for filename in ('cases.json', 'cases-ordinance.json'):
                rows = json.loads((fixture / filename).read_text())['cases']
                text = (fixture / 'sample-input.md').read_text() if filename == 'cases.json' else '\n'.join(c['claim'] for c in rows)
                quote = await call(session, 'estimate', dict(kind='law_check', policy_text=text, public_check=PUBLIC))
                started = await call(session, 'start_run', dict(plan_id=quote['plan_id']))
                async with asyncio.timeout(20):
                    while True:
                        state = await call(session, 'get_run', dict(id=started['id']))
                        if state['status'] in {'completed', 'failed'}:
                            assert state['status'] == 'completed', state
                            break
                        await asyncio.sleep(.01)
                result = state['result']
                assert [c['verdict'] for c in result['claims']] == [c['expected'] for c in rows]
                assert result['summary']['text'].splitlines()[-2] == law_check.NOTICE
                if filename == 'cases.json':
                    fixed = await call(session, 'apply_fixes', dict(review_id=result['id'], accept=['법2']))
                    item = next(i for i in fixed['intent']['items'] if i['source'] == 'law:법2')
                    await call(session, 'check_intent', dict(from_id=fixed['id'], release=[dict(item_id=item['item_id'], kind='intended', reason='수정 의도')]), code='release_rejected')
                    await call(session, 'apply_fixes', dict(review_id=result['id'], reject=[dict(number='법3', reason='확인 전')]), code='decision_rejected')
                    saved = await call(session, 'save_review', dict(id=result['id'], path=str(tmp_path / 'saved')))
                    assert len(saved['paths']) == 2
    asyncio.run(scenario())


def test_mock_review_loop_stdio(offline_env, tmp_path):
    async def scenario():
        async with connection(offline_env) as session:
            setup = await call(session, "check_setup")
            assert setup["ready_by_kind"]["review"]
            example = await call(session, "try_example", summary=False)
            assert example["review_example"]["hand_authored"]
            assert example["review_example"]["approval_status"] == "pending_owner"
            assert example["review_example"]["cost_usd"] == 0
            await call(session, "estimate", {"kind": "review", "policy_text": POLICY}, "public_check_required")
            quote = await call(session, "estimate", dict(kind="review", policy_text=POLICY, public_check=PUBLIC))
            assert quote["estimated_cost_usd"] == dict(low=0, mid=0, high=0)
            assert quote["cap_check"] == {"mode": "mock_bypass"}
            assert quote["masked"] == {"휴대전화": 1}
            assert all(word in quote["summary"]["text"] for word in ["예상", "예약", "보내는 곳", "외부 전송 없음", "가린 항목"])
            first = await review(session, policy_text=POLICY, public_check=PUBLIC)
            assert first["full_pass"] and first["dropped"]["quote_mismatch"] == 1
            assert all(first["counts"][key] for key in ["block", "fix", "nice"])
            assert any(f["fix_status"] == "policy_change" for f in first["findings"])
            ready = [f for f in first["findings"] if f["fix_status"] == "ready"]
            assert len(ready) >= 2
            fixed = await call(session, "apply_fixes", dict(review_id=first["id"], accept="ready_all"))
            assert fixed["intent"]["open_blocks"] == 0
            assert "50,000원" in fixed["text"]
            edited = POLICY.replace("18:00", "17:30")
            modified = await call(session, "apply_fixes", dict(review_id=first["id"], edited_text=edited,
                public_check=PUBLIC, accept=[f["number"] for f in ready]))
            assert modified["intent"]["open_blocks"] == 1
            await call(session, "estimate", dict(kind="review", from_id=modified["id"]), "intent_blocked")
            item = modified["intent"]["items"][0]
            await call(session, "check_intent", dict(from_id=modified["id"], release=[dict(item_id=item["item_id"], kind="intended", reason="")]), "release_rejected")
            released = await call(session, "check_intent", dict(from_id=modified["id"], release=[dict(item_id=item["item_id"], kind="intended", reason="원문에 있는 마감 시각으로 통일")]))
            assert released["open_blocks"] == 0 and released["released_blocks"] == 1
            second = await review(session, from_id=modified["id"])
            assert "여기서 멈춰도 됩니다" in second["summary"]["text"]
            await call(session, "estimate", dict(kind="review", from_id=modified["id"]), "review_limit")
            await call(session, "estimate", {"kind": "law_check"}, "feature_disabled")
            await call(session, "estimate", {"kind": "reask"}, "feature_disabled")
            await call(session, "apply_fixes", dict(review_id=modified["id"], accept=[1]), "wrong_id_kind")
            secret = "do-not-echo-this-extra-value"
            response = await session.call_tool("estimate", dict(kind="review", policy_text=POLICY, hidden=secret))
            assert response.isError and secret not in response.model_dump_json()
            redo = await call(session, "apply_fixes", dict(review_id=first["id"], redo_from=modified["id"], accept=[ready[0]["number"]]))
            assert "18:00" not in redo["text"]
            assert redo["parent_id"] == first["version_id"]
            assert redo["batch"]["edited_input"] == edited
            assert [c["source"] for c in redo["changes"]] == [f"fix:{ready[0]['number']}"]
            assert redo["text"] != modified["text"]
            await call(session, "apply_fixes", dict(review_id=first["id"], redo_from=modified["id"], edited_text=edited), "input_rejected")
            case_id, review_id = first["case_id"], second["id"]
        async with connection(offline_env) as session:
            restored = await call(session, "get_run", {"id": review_id, "view": "full"})
            assert restored["result"]["id"] == review_id
            saved = await call(session, "save_review", {"id": case_id})
            saved_again = await call(session, "save_review", {"id": case_id})
            assert saved["paths"] != saved_again["paths"]
            for path in saved["paths"] + saved_again["paths"]:
                assert Path(path).is_file()
        assert not (tmp_path / "data" / "ledger").exists()
    asyncio.run(scenario())


def test_incomplete_rejection_and_public_confirmation_stdio(offline_env):
    async def scenario():
        async with connection(offline_env) as session:
            # The mock plain lens fails twice on this marker, then succeeds on the retry run.
            first = await review(session, policy_text=POLICY + "\n모의 형식 오류", public_check=PUBLIC)
            assert first["status"] == "incomplete" and not first["full_pass"]
            assert "여기서 멈춰도 됩니다" not in first["summary"]["text"]
            second = await review(session, from_id=first["version_id"])
            assert second["full_pass"]
            assert "여기서 멈춰도 됩니다" not in second["summary"]["text"]
            blockers = [f for r in [first, second] for f in r["findings"] if f["severity"] == "block"]
            rejected = await call(session, "apply_fixes", dict(review_id=[first["id"], second["id"]],
                reject=[dict(number=f["number"], reason="담당 창구에서 확인한 접수 안내") for f in blockers]))
            assert rejected["schema"] == "pp.case/1" and len(rejected["versions"]) == 1
            assert len(rejected["decisions"]) == len(blockers)
            assert rejected["state"]["stop"] == "may_stop"
            confirmed = await review(session, policy_text=POLICY + "\n내부 검토 후 개별 통보", public_check={**PUBLIC, "i_confirm_public": True})
            fixed = await call(session, "apply_fixes", dict(review_id=confirmed["id"], accept="ready_all"))
            await call(session, "estimate", dict(kind="review", from_id=fixed["id"]))
    asyncio.run(scenario())


@pytest.mark.parametrize("addition,is_block", [("□ 월 이용료 50,000원", True),
    ("○ 2026. 12. 1.부터 접수", True), ("[주차 2대]", True), ("□ 신청 방법", False)])
def test_intent_value_bearing_heading_is_new_sentence(addition, is_block):
    from pp.intent_check import compare
    result = compare(POLICY, POLICY + "\n" + addition)
    assert result["open_blocks"] == int(is_block)
    assert result["alignment"]["new_heading"] == int(not is_block)
    if is_block:
        assert result["items"][0]["item_kind"] == "new_sentence"
        assert result["items"][0]["code"] == "B4"


def test_estimate_over_cap_non_mock(offline_env, monkeypatch):
    monkeypatch.delenv("PP_LLM_PROVIDER")
    import socket
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("network forbidden"))
    jobs = Jobs()
    try:
        with budget.use_prices({"llm": (1, 5), "jev": (0, 0)}):
            with pytest.raises(mcp_setup.SetupError) as caught:
                jobs.estimate(POLICY, kind="review", public_check=PUBLIC, limits={"max_cost_usd": .0001})
            assert caught.value.code == "estimate_over_cap"
    finally:
        jobs.close()


def test_law_fixtures_integrated():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(["git", "merge-base", "--is-ancestor", "ae3bcc3", "HEAD"], cwd=root, check=True)
    folder = Path(__file__).parent / "fixtures" / "law_check"
    assert {p.name for p in folder.iterdir()} == {"README.md", "cases.json", "cases-ordinance.json", "sample-input.md", "result.md", "prompts"}
    from pp import law_check
    assert len(law_check.verify_pin()) == 7
    for name, expected in [("cases.json", {"correct": 2, "wrong": 3, "conditional": 1}),
                            ("cases-ordinance.json", {"correct": 2, "wrong": 4, "needs_check": 1, "split_by_date": 1})]:
        cases = json.loads((folder / name).read_text())["cases"]
        assert Counter(case["expected"] for case in cases) == expected
