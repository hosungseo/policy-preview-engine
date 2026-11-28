"""Offline regressions from the independent launch review."""
import asyncio
import json
from pathlib import Path

import pytest

from pp import config, jev, law_check, law_mcp, mcp_setup, monthly, pii_mask, recipients, service
from test_egm_mock_e2e import offline_env  # noqa: F401
from test_law_boundaries import claim, node


@pytest.fixture(autouse=True)
def isolated(offline_env):
    pass


def test_public_real_start_requires_estimate(monkeypatch):
    from pp.mcp import create_server
    monkeypatch.delenv('PP_MOCK', raising=False)
    monkeypatch.setenv('PP_LLM_PROVIDER', 'anthropic')
    monkeypatch.setattr(mcp_setup, 'mock_mode', lambda: False)
    from pp.jobs import Jobs
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'fake-credential')
    monkeypatch.setattr(Jobs, 'start', lambda *a, **k: pytest.fail('paid work must never be scheduled without a plan'))
    server = create_server()
    async def call():
        return await server.call_tool('start_run', dict(policy_text='공개 정책 안내', i_confirm_public=True))
    result = asyncio.run(call())
    assert 'estimate_required' in str(result)


@pytest.mark.parametrize('ending', ['고시', '조례'])
def test_law_name_cannot_smuggle_notice(ending):
    name = '서울시 긴급생활지원금은 가구원 수에 따라 차등 지급하는 ' + ending
    guard = law_mcp.Guard(name + '를 시행합니다.')
    guard.names.add(name)
    with pytest.raises(law_mcp.GuardBlocked):
        guard.check('search_ordinances' if ending == '조례' else 'search_law_name', {'query': name})


@pytest.mark.parametrize('a,b', [('미만', '이내'), ('초과', '이상'), ('미만', '이하'), ('초과', '최소')])
def test_strict_and_inclusive_operators_differ(a, b):
    assert law_check.machine(claim('기한은 30일 ' + a), [node('기한은 30일 ' + b)])['decisive'] != 'correct'


def test_single_source_exception_requires_condition_check():
    fact = law_check.machine(claim('기한은 30일 이내입니다.'), [node('기한은 30일 이내입니다. 다만 특별한 경우에는 연장합니다.')])
    assert fact['decisive'] != 'correct'
    assert fact['condition'] is True


def test_government_lookalike_email_is_masked():
    masked, _, mapping = pii_mask.mask('citizen@go.kr.evil.com public@go.kr')
    assert 'citizen@' not in masked and 'public@go.kr' in masked
    assert pii_mask.restore(masked, mapping) == 'citizen@go.kr.evil.com public@go.kr'


def test_quote_uses_the_execution_recipient(monkeypatch):
    monkeypatch.setattr(mcp_setup, 'mock_mode', lambda: False)
    monkeypatch.setenv('PP_JEV_PROVIDER', 'api')
    monkeypatch.setenv('PP_LLM_PROVIDER', 'anthropic')
    monkeypatch.setenv('PP_DECISION_PROVIDER', 'typesafe')
    credentials = service.Credentials(typesafe='fake-credential')
    rows = recipients.ask(credentials, {'available': True})
    distribution = next(row for row in rows if row['stage'] == 'distribution')
    with jev.use_key(credentials.typesafe):
        assert jev.api_url() == jev.TYPESAFE_API
    assert distribution['provider'] == 'TypeSafe'
    assert '로컬' not in distribution['label']


def test_example_never_exposes_approval_state():
    result = mcp_setup.try_example()
    assert not any(word in json.dumps(result, ensure_ascii=False) for word in ('pending_owner', '오너 승인', 'approval_status'))
    from pp.archived_examples import REVIEW_EXAMPLES
    assert REVIEW_EXAMPLES[0]['approval_status'] == 'pending_owner'


def test_default_data_survives_install_changes(monkeypatch, tmp_path):
    monkeypatch.delenv('PP_DATA_DIR')
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path / 'persistent'))
    monkeypatch.setattr(config, 'REPO_ROOT', tmp_path / 'install-one')
    one = config.data_dir()
    monkeypatch.setattr(config, 'REPO_ROOT', tmp_path / 'install-two')
    assert config.data_dir() == one
    assert monthly._root() == one / 'ledger'


def test_ledger_error_hides_local_paths():
    assert '/private/' not in str(monthly._unavailable(Path('/private/sensitive/ledger')))


def test_law_readiness_requires_resources_and_flag(monkeypatch):
    monkeypatch.delenv('PP_EGM_LAWCHECK', raising=False)
    assert mcp_setup.check_setup()['ready_by_kind']['law_check'] is False


def test_paid_ask_masks_every_model_payload(fake_models, monkeypatch):
    from pp import budget, llm, react
    raw = '010-1234-5678 citizen@example.com'
    text = '공개 교통 지원 안내\n문의 ' + raw + '\n신청서는 창구에 제출합니다.'
    sent, stages = [], set()
    old_react, old_judge, old_clarity = react.run_reactions, service.numbers.judge, service.jev_panel.check_clarity
    def spy(stage, fn):
        def call(*args, **kw):
            stages.add(stage)
            sent.append(json.dumps([args, kw], ensure_ascii=False, default=str))
            return fn(*args, **kw)
        return call
    monkeypatch.setattr(react, 'run_reactions', spy('react', old_react))
    monkeypatch.setattr(service.numbers, 'judge', spy('judge', old_judge))
    monkeypatch.setattr(service.jev_panel, 'check_clarity', spy('clarity', old_clarity))
    original = jev.evaluate
    def fake(*args, **kw):
        with jev.use_mock(True):
            return original(*args, **kw)
    monkeypatch.setattr(jev, 'evaluate', fake)
    result = service.run_policy(text, sample=12, decision_sample=12, i_confirm_public=True,
                                credentials=service.Credentials('fake-anthropic', 'fake-typesafe'))
    assert stages == {'react', 'judge', 'clarity'}
    assert all('010-1234-5678' not in p and 'citizen@example.com' not in p for p in sent)
    assert 'mapping' not in result and result['masked']['휴대전화'] == 1
    assert result['estimate']['policy_chars'] == len(text)


from test_public_interfaces import fake_models  # noqa: E402,F401


def test_two_installs_share_monthly_total_and_ledger_lock(monkeypatch, tmp_path):
    from pp import filelock_util
    monkeypatch.delenv('PP_DATA_DIR')
    monkeypatch.setenv('HOME', str(tmp_path / 'user'))
    monkeypatch.setattr(mcp_setup, 'mock_mode', lambda: False)
    monkeypatch.setattr(config, 'REPO_ROOT', tmp_path / 'one')
    first = monthly.reserve('ask', .1)
    monthly.settle(first, {'cost_usd': .05})
    first.close()
    lock = monthly._root() / 'ledger.lock'
    monkeypatch.setattr(config, 'REPO_ROOT', tmp_path / 'two')
    assert monthly.status()['this_month']['settled_krw'] == 80
    assert monthly._root() / 'ledger.lock' == lock
    with lock.open('r+') as a, lock.open('r+') as b:
        filelock_util.lock_file(a, nonblocking=True)
        try:
            with pytest.raises(OSError):
                filelock_util.lock_file(b, nonblocking=True)
        finally:
            filelock_util.unlock_file(a)


def test_legacy_migration_preserves_cases_and_totals_without_overwrite(monkeypatch, tmp_path):
    from pp import data_paths
    legacy, destination = tmp_path / 'old', tmp_path / 'new'
    monkeypatch.setenv('PP_DATA_DIR', str(legacy))
    monkeypatch.setattr(mcp_setup, 'mock_mode', lambda: False)
    reservation = monthly.reserve('ask', .1)
    monthly.settle(reservation, {'cost_usd': .1})
    reservation.close()
    case_file = legacy / 'cases/cs_12345678/v0.json'
    case_file.parent.mkdir(parents=True)
    case_file.write_text('{"original": true}')
    data_paths.migrate(legacy, destination)
    monkeypatch.setenv('PP_DATA_DIR', str(destination))
    assert monthly.status()['this_month']['settled_krw'] == 160
    assert (destination / 'cases/cs_12345678/v0.json').read_bytes() == case_file.read_bytes()
    assert case_file.exists()
    data_paths._seen.clear()
    data_paths.migrate(legacy, destination)
    assert monthly.status()['this_month']['settled_krw'] == 160
    data_paths._seen.clear()
    case_file.write_text('{"conflict": true}')
    with pytest.raises(mcp_setup.SetupError):
        data_paths.migrate(legacy, destination)
    assert (destination / 'cases/cs_12345678/v0.json').read_text() == '{"original": true}'


def test_law_lookup_counts_actual_overlapping_bytes(monkeypatch):
    from pp import law_mcp_stub
    client = law_mcp.Client('행정기본법에 따른 공개 안내', replay=law_mcp_stub.Replay())
    client.call('search_law_name', query='행정기본법')
    assert client.outbound['notice_chars'] == len('행정기본법'.encode('utf-8'))
    assert client.outbound['notice_bytes'] == client.outbound['notice_chars']


def test_expanded_replacement_cannot_renumber_immutable_rows():
    from pp import lines, review_lenses
    original = '짧은 문장입니다. ' + '가' * 184
    assert len(lines.split(original)) == 1
    fix = dict(op='replace', line='L001', from_quote='짧은', to='아주 많이 길게 표현한')
    assert review_lenses.fix_status(fix, lines.split(original)) == 'invalid'


def test_law_masking_preserves_original_line_ids_and_restores_quotes(monkeypatch):
    from pp import budget, lines, llm
    monkeypatch.setenv('PP_EGM_LAWCHECK', '1')
    email = 'x' * 210 + '@example.com'
    text = '문의 ' + email + '. 다음 문장입니다.\n기한은 30일 이내입니다.'
    original = lines.split(text)
    assert len(original) == 3
    def extract(*args, **kw):
        notice = json.loads(args[2])['notice']
        assert email not in notice
        return dict(notice_period=None, claims=[claim(r) for r in notice.splitlines() if r.startswith(('문의', '기한'))])
    monkeypatch.setattr(llm, 'complete_json', extract)
    with budget.Budget(budget.Limits(), None).scope():
        result = law_check.run(dict(text=text, lines=original), budget.Limits())
    assert result['claims'][1]['spans'][0]['start'] == 'L003'
    assert email in result['claims'][0]['notice_quote']
    assert '⟦' not in json.dumps(result, ensure_ascii=False)


def test_release_docs_and_metadata_use_v1():
    import tomllib
    root = Path(__file__).resolve().parents[2]
    assert tomllib.loads((root / 'pyproject.toml').read_text())['project']['version'] == '1.0.0'
    assert json.loads((root / '.claude-plugin/plugin.json').read_text())['version'] == '1.0.0'
    for relative in ('README.md', 'docs/harnesses.md', 'docs/install-verification.md'):
        text = (root / relative).read_text()
        assert 'policy-preview-engine@v1.0.0' in text
        assert 'policy-preview-engine@ae3bcc' not in text
    assert '태그를 만든 즉시' in (root / 'docs/install-verification.md').read_text()


def test_public_docs_have_no_internal_decision_markers():
    root = Path(__file__).resolve().parents[2]
    for path in (root / 'docs').rglob('*.md'):
        text = path.read_text()
        assert not any(word in text for word in ('백번 결정', '백번이 정함', '오너 확정', '/Users/', 'orca_session_id:', 'plugin://'))


def test_missing_effective_date_does_not_crash_date_split(monkeypatch):
    from pp import lines, llm
    from test_law_boundaries import client
    before = node('기한은 30일 이내입니다.')
    before.pop('effective')
    after = node('기한은 15일 이내입니다.', effective='2027-02-12')
    monkeypatch.setattr(llm, 'complete_json', lambda *a, **k: dict(code='wrong', basis=[], reason='시행일 확인', conditions=[], split=[], suggested_text=[]))
    c = claim()
    result = law_check.evaluate(client(), c, [before, after], {'from': '2027-01-01', 'to': '2027-03-31', 'action': '처분'}, lines.split(c['text']), mock=True)
    assert result['verdict'] == 'split_by_date'
    assert result['severity'] != 'block'


def test_unknown_effective_date_is_not_a_calendar_boundary(monkeypatch):
    from pp import lines, llm
    from test_law_boundaries import client
    monkeypatch.setattr(llm, 'complete_json', lambda *a, **k: dict(code='needs_check', basis=[], reason='시행일 확인', conditions=[], split=[], suggested_text=[]))
    c = claim('기한은 30일 이내입니다.')
    result = law_check.evaluate(client(), c, [node('기한은 15일 이내입니다.', effective='2027-02-99')],
                                {'from': '2027-01-01', 'to': '2027-03-31', 'action': '처분'}, lines.split(c['text']), mock=True)
    assert result['verdict'] == 'needs_check'


def test_public_result_notices_match_the_approved_sentence():
    from pp import numbers, numbers_copy
    text = (Path(__file__).resolve().parents[2] / 'README.md').read_text()
    assert public_notice() in text
    assert numbers.NOTICE == numbers_copy.BANNER == public_notice()


def public_notice():
    from pp import public_rules
    return public_rules.NOTICE


def test_caps_explain_ask_and_review_scopes():
    from pp import public_rules
    quote = service.estimate('공개 가상 문안입니다.')
    assert quote['cap_notice'] == public_rules.CAP_NOTICE
    assert all(word in quote['cap_notice'] for word in ('10,000원', 'ask', '$10(16,000원)', '월 50,000원'))
    assert service.normalize_limits().max_cost_usd == 10


def test_review_sorting_uses_numeric_line_ids(monkeypatch):
    from pp import budget, lines, llm, review_lenses
    from copy import deepcopy
    text = '\n'.join(['공개 안내 문장입니다.'] * 1001)
    def fake(*args, **kw):
        return dict(findings=[dict(severity='fix', code=None, spans=[dict(start=n, end=n, quote='공개 안내 문장입니다.')],
                                   problem='표현 확인', reason='표현 확인', fix=dict(op='none')) for n in ('L1000', 'L999')])
    monkeypatch.setattr(llm, 'complete_json', fake)
    result = review_lenses.run(dict(text=text, lines=lines.split(text)), [review_lenses.LENSES[0]], budget.Limits())
    assert [f['spans'][0]['start'] for f in result['findings']] == ['L999', 'L1000']
    assert result['unchanged_line_new_findings'] is None


def test_spanless_law_finding_is_rejected_without_mutation():
    from pp import case, fixes
    from test_egm_p4 import install
    cid, vid, rid = install('공개 가상 안내입니다.', [dict(op='none')], law=True)
    with case.locked(cid) as record:
        artifact = record.artifact(rid)
        artifact['claims'][0]['spans'] = []
        # Simulate a persisted multi-line claim produced before this fix.
        path = case.folder(cid) / (rid.split('.')[-1] + '.json')
        path.write_text(json.dumps(artifact, ensure_ascii=False))
    before = case.load(cid)
    with pytest.raises(mcp_setup.SetupError) as error:
        fixes.apply_fixes(rid, accept=['법2'])
    assert error.value.code == 'decision_rejected'
    assert case.load(cid) == before


def test_approved_title_overlap_is_counted_inside_assembled_citation():
    title = '부산광역시 주차장 설치 및 관리 조례'
    assert law_mcp.overlap_bytes(title + ' 제8조', '이 안내는 ' + title + '에 따릅니다.') == len(title.encode('utf-8'))


@pytest.mark.parametrize('platform,variable,tail', [
    ('darwin', None, 'Library/Application Support/policy-preview'),
    ('win32', 'APPDATA', 'policy-preview'),
    ('linux', 'XDG_DATA_HOME', 'policy-preview'),
])
def test_platform_data_locations(monkeypatch, tmp_path, platform, variable, tail):
    from pp import data_paths
    monkeypatch.setattr(data_paths.sys, 'platform', platform)
    monkeypatch.setenv('HOME', str(tmp_path))
    if variable:
        monkeypatch.setenv(variable, str(tmp_path))
    assert data_paths.user_data_dir() == tmp_path / tail


def test_migration_refuses_unfinished_legacy_reservations(monkeypatch, tmp_path):
    from pp import data_paths
    legacy, destination = tmp_path / 'legacy', tmp_path / 'new'
    monkeypatch.setenv('PP_DATA_DIR', str(legacy))
    monkeypatch.setattr(mcp_setup, 'mock_mode', lambda: False)
    reservation = monthly.reserve('ask', .1)
    try:
        with pytest.raises(mcp_setup.SetupError):
            data_paths.migrate(legacy, destination)
        assert not list((destination / 'ledger').glob('????-??.json'))
    finally:
        monthly.settle(reservation, {'cost_usd': 0})
        reservation.close()
