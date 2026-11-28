"""Offline P7 producer contracts: fixtures are evidence, never live legal advice."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import socket
import time

import pytest

from pp import case, fixes, jobs, lines, mcp_setup, service
from test_egm_mock_e2e import PUBLIC, offline_env  # noqa: F401

FIXTURES = Path(__file__).parent / 'fixtures/law_check'


@pytest.fixture(autouse=True)
def offline(offline_env, monkeypatch):
    monkeypatch.setenv('PP_EGM_LAWCHECK', '1')
    def forbidden(*args, **kwargs):
        pytest.fail('external transport forbidden')
    monkeypatch.setattr(socket.socket, 'connect', forbidden)
    monkeypatch.setattr(service, '_anthropic_open', forbidden)


def run(text):
    with_worker = jobs.Jobs()
    try:
        quote = with_worker.estimate(kind='law_check', policy_text=text, public_check=PUBLIC)
        started = with_worker.start_planned(plan_id=quote['plan_id'])
        for _ in range(2000):
            state = with_worker.get(started['id'])
            if state['status'] in {'completed', 'failed'}:
                assert state['status'] == 'completed', state
                return quote, state['result']
            time.sleep(.005)
        pytest.fail('law check did not finish')
    finally:
        with_worker.close()


@pytest.mark.parametrize('filename,distribution', [
    ('cases.json', dict(correct=2, wrong=3, conditional=1)),
    ('cases-ordinance.json', dict(correct=2, wrong=4, needs_check=1, split_by_date=1)),
])
def test_fourteen_case_fixture_replay(filename, distribution, tmp_path):
    fixture = json.loads((FIXTURES / filename).read_text())
    text = ((FIXTURES / 'sample-input.md').read_text() if filename == 'cases.json' else
            '\n'.join(row['claim'] for row in fixture['cases']))
    quote, result = run(text)
    assert result['schema'] == 'pp.lawcheck/1' and result['status'] == 'completed'
    assert Counter(c['verdict'] for c in result['claims']) == distribution
    assert all(c['kind'] in {'amount', 'deadline', 'target', 'requirement'} for c in result['claims'])
    assert result['law_side_pin']['readme_sha256']
    assert result['law_side_pin']['cases_sha256'] and result['law_side_pin']['prompt_version']
    assert result['outbound']['notice_chars'] >= 0
    assert result['outbound'].get('notice_bytes', 0) == result['outbound']['notice_chars']
    assert result['outbound']['guard_blocked'] == 0
    assert quote['recipients'] == result['recipients']
    assert any(r['stage'] == 'law_mcp' for r in result['recipients'])
    assert result['budget']['cost_usd'] == 0
    assert f"공고와 겹치는 조회값 {result['outbound']['notice_chars']}바이트" in result['summary']['text']
    assert result['summary']['text'].splitlines()[-2].startswith('이 결과는 법령 원문과의 대조')
    assert not any(word in c['label'] for c in result['claims'] for word in ('틀림', '위법', '오류'))
    assert all(c['code'] == 'B5' for c in result['claims'] if c['verdict'] == 'wrong')
    saved = with_export(result['id'], tmp_path)
    assert all(r in saved['recipients'] for r in result['recipients'])


def with_export(value, target):
    from pp import review_export
    saved = review_export.save_case(value, str(target))
    return json.loads(Path(saved['paths'][0]).read_text())


def test_law_fix_intent_and_b5_producer_bridge():
    _, result = run((FIXTURES / 'sample-input.md').read_text())
    changed = fixes.apply_fixes(result['id'], accept=['법2'])
    assert '통지받은 날부터 15일 이내' in changed['text']
    item = next(i for i in changed['intent']['items'] if i['source'] == 'law:법2')
    with pytest.raises(mcp_setup.SetupError):
        fixes.check_intent(changed['id'], [dict(item_id=item['item_id'], kind='intended', reason='수정 의도')])
    with pytest.raises(mcp_setup.SetupError) as error:
        fixes.apply_fixes(result['id'], reject=[dict(number='법3', reason='확인 전')])
    assert error.value.code == 'decision_rejected'
    before = len(case.load(result['case_id'])['versions'])
    fixes.apply_fixes(result['id'], reject=[dict(number='법3', reason='담당 부서 확인', dept_confirmed=True)])
    assert len(case.load(result['case_id'])['versions']) == before


def test_author_pins_and_fail_closed_drift(tmp_path, monkeypatch):
    from pp import law_check
    pins = law_check.verify_pin()
    assert pins['prompts/1-extract-claims.md'] == 'dc6fffc21589eeef99055faa95714d5201f61204538a534be837c928fc360595'
    assert pins['prompts/2-judge.md'] == 'bff5eed1546e8f4129ee09bf71caac958a4f2bec60afb136984bd4b7d66d5a14'
    monkeypatch.setenv('PP_LAW_CHECK_DIR', str(tmp_path))
    with pytest.raises(mcp_setup.SetupError) as error:
        law_check.verify_pin()
    assert error.value.code == 'feature_disabled'


@pytest.mark.parametrize('tool,args', [
    ('search_situation', {'query': '지원 대상 주민에게 지급하는 비공개 문장'}),
    ('search_law_name', {'query': '공무원 제안 규정', 'notice': '보내면 안 됨'}),
    ('get_article', {'mst': '277701', 'no': '11', 'consent': True}),
    ('get_article', {'mst': '999999', 'no': '11'}),
    ('search_law_name', {'query': '⟦휴대전화1⟧법'}),
    ('search_law_name', {'query': '지원 대상 주민에게 지급하는 비공개 문장법'}),
])
def test_outbound_allowlist_blocks_notice_and_unknown_fields(tool, args):
    from pp.law_mcp import Guard, GuardBlocked
    guard = Guard('지원 대상 주민에게 지급하는 비공개 문장')
    with pytest.raises(GuardBlocked):
        guard.check(tool, args)


@pytest.mark.parametrize('text,expected', [('100분의 50', ('ratio', 50)), ('50퍼센트', ('ratio', 50)),
    ('3천만원', ('money', 30000000)), ('30,000,000원', ('money', 30000000)), ('4배', ('multiple', 4))])
def test_law_value_normalization(text, expected):
    from pp.law_check import values
    assert expected in [(v['kind'], v['value']) for v in values(text)]


@pytest.mark.parametrize('text,claim,old,new,judged,op', [
    ('기한 30일 이내입니다.', '기한 30일 이내입니다.', '30일', '15일', 'machine', 'replace'),
    ('기한 **30일 이내**입니다.', '기한 30일 이내입니다.', '30일', '15일', 'machine', 'replace'),
    ('기한 30일\n이내입니다.', '기한 30일\n이내입니다.', '30일', '15일', 'machine', 'none'),
    ('30일입니다. 30일입니다.', '30일입니다.', '30일', '15일', 'machine', 'none'),
    ('기한 30일 이내입니다.', '다른 문장', '30일', '15일', 'machine', 'none'),
    ('기한 30일 이내입니다.', '기한 30일 이내입니다.', '30일', '15일', 'interpretation', 'none'),
    ('기한 30일 이내입니다.', '기한 30일 이내입니다.', '30일 이내', '15일 이상', 'machine', 'none'),
])
def test_law_fix_adapter_cases(text, claim, old, new, judged, op):
    from pp.law_check import fix_adapter
    fix = fix_adapter(lines.split(text), claim, old, new, judged)
    assert fix['op'] == op


def test_two_thousand_character_law_quote(monkeypatch):
    monkeypatch.setenv('PP_LLM_PROVIDER', 'anthropic')
    from pp import law_check
    quote, _ = law_check.estimate('가' * 2000, public_check=PUBLIC)
    assert quote['estimated_cost_usd']['mid'] <= .09
    assert 0 < quote['estimated_cost_usd']['high'] <= .73
    assert quote['requires_consent']


def test_health_failure_is_free_and_does_not_count(monkeypatch):
    from pp import law_check
    from pp.law_mcp_stub import Replay
    monkeypatch.setattr(Replay, 'request', lambda *a: (_ for _ in ()).throw(RuntimeError('untrusted remote body')))
    _, result = run('공개 가상 공고입니다.')
    assert result['status'] == 'incomplete' and result['paid_calls'] == 0
    assert result['error_code'] == 'law_mcp_unavailable'
    assert case.load(result['case_id'])['remaining']['law_checks'] == 3
