"""P5 copy and saved presentation contracts, with mock-only artifacts."""
import json
from pathlib import Path

from test_egm_mock_e2e import PUBLIC
from test_egm_p3 import real_fake, finding, wait  # noqa: F401
from pp import mcp_copy, mcp_setup


def test_setup_separates_free_example_from_later_paid_configuration(monkeypatch, tmp_path):
    monkeypatch.setenv('PP_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('PP_LLM_PROVIDER', 'cli')
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    monkeypatch.setattr(mcp_setup, 'panel_ready', lambda: False)
    result = mcp_setup.check_setup()
    assert not result['ready'] and result['free_trial_available']
    text = json.dumps(result, ensure_ascii=False)
    assert '무료 예시는 지금 가능' in text and '유료 설정은 나중' in text
    assert '무료 예시 보여 줘' in text
    assert result['next_action'].startswith('다음 할 일:')


def test_missing_key_has_natural_language_free_option_and_desktop_path():
    text = str(mcp_setup.SetupError('missing_model_key'))
    assert '무료 예시 보여 줘' in text
    assert 'Desktop' in text and '설치 담당자' in text
    assert '채팅에 키' not in text and 'JSON에 키를' not in text


def test_guide_and_review_menu_cover_complete_loop_without_premature_law_check():
    guide = mcp_copy.GUIDE_START
    prompt = mcp_copy.PROMPTS['review_first']
    text = '\n'.join(s.text for s in prompt.steps)
    for phrase in ['2, 4번 받아 줘', '수정안 검토받아 줘', '정책 내용 바뀐 데 없는지 봐 줘', '이미 공개됐거나 가상인 문안만']:
        assert phrase in guide
    for phrase in ['start_run', 'get_run', 'ready_all', '사용자의 말', 'save_review']:
        assert phrase in text
    assert mcp_copy.REVIEW_LEGAL_NOTICE in guide
    assert '근거 법령과 맞는지 봐 줘' not in guide
    assert guide.rstrip().splitlines()[-1].startswith('다음 할 일:')


def test_readme_keeps_three_steps_then_complete_review_dialogue():
    readme = (Path(__file__).resolve().parents[2] / 'README.md').read_text()
    assert readme.index('## 처음 3단계') < readme.index('무료 예시 보여 줘') < readme.index('이 공고문 검토받아 줘') < readme.index('## Install 상세')
    assert '실제 검토 실행은 아직 열리지 않았습니다' not in readme
    for text in ['2, 4번 받아 줘', '취지 확인', '수정안 검토받아 줘', '월 상한', '저장해 줘']:
        assert text in readme


def test_saved_markdown_numbers_statuses_intent_cost_caps_and_next_action(real_fake, tmp_path):
    from pp.jobs import Jobs
    calls, answers = real_fake
    answers.extend([{'findings': [finding()]}] + [{'findings': []}] * 4)
    jobs = Jobs()
    try:
        quote = jobs.estimate('가상 접수 안내입니다.\n접수는 18:00까지 받습니다.', kind='review', public_check=PUBLIC)
        reviewed = wait(jobs, jobs.start_planned(plan_id=quote['plan_id']))
        fixed = jobs.apply_fixes(reviewed['id'], edited_text='가상 접수 안내입니다.\n접수는 17:30까지 받습니다.', public_check=PUBLIC)
        releases = [dict(item_id=i['item_id'], kind='dept_confirmed', reason='담당자가 공개 시각을 확인함') for i in fixed['intent']['items'] if i['severity'] == 'block']
        jobs.check_intent(fixed['id'], release=releases)
        saved = jobs.save_review(reviewed['case_id'], path=str(tmp_path / 'export'))
        md = next(Path(p).read_text() for p in saved['paths'] if p.endswith('.md'))
        data = next(json.loads(Path(p).read_text()) for p in saved['paths'] if p.endswith('.json'))
        assert '```json' not in md
        assert md.index('막아야 할 것') < md.index('지적 내용')
        for phrase in ['고치면 좋은 것', '있으면 좋은 것', '고침 상태', '취지 확인', '담당자가 공개 시각을 확인함', 'B5', '정산', '예약', '월 상한', '실제 사람 확인 전', mcp_copy.REVIEW_LEGAL_NOTICE, '해외 서버 전송(Anthropic, 미국)']:
            assert phrase in md
        assert md.rstrip().splitlines()[-1].startswith('다음 할 일:')
        assert data['recipients']
        assert 'law_checks' in data['case']
    finally:
        jobs.close()


def test_p5_readme_dialogue_and_copy_have_no_forbidden_claims():
    from pp import numbers_copy
    readme = (Path(__file__).resolve().parents[2] / 'README.md').read_text()
    dialogue = readme.split('## 무료 예시 다음: 내 공고문 검토받기')[1].split('## Install 상세')[0]
    assert numbers_copy.violations(dialogue) == []
    assert numbers_copy.violations(mcp_copy.GUIDE_START) == []
    for name in ['다이슨', '에드', '짐보', '프라이데이', '버비스', '스케일']:
        assert name not in dialogue


def test_saved_mock_markdown_keeps_law_b5_and_never_claims_clearance(tmp_path, monkeypatch):
    from pp import case, review_export
    monkeypatch.setenv('PP_LLM_PROVIDER', 'mock')
    monkeypatch.setenv('PP_DATA_DIR', str(tmp_path / 'data'))
    # Synthetic law records exercise the P4 B5 consumer; P7's producer remains disabled.
    case_id, _ = case.create('접수 기간은 30일입니다.', PUBLIC)
    with case.locked(case_id) as record:
        law_id = case_id + '.law1'
        version_id = case_id + '.v0'
        record.put(dict(schema='pp.lawcheck/1', id=law_id, version_id=version_id,
                        claims=[dict(number='법1', code='B5', severity='block', problem='근거 원문과 다름',
                                     fix_status='none', fix={'op': 'none'})]))
        record.data['law_checks'].append(dict(id=law_id, version_id=version_id))
    saved = review_export.save_case(case_id, str(tmp_path / 'saved'))
    md = next(Path(p).read_text() for p in saved['paths'] if p.endswith('.md'))
    assert '열린 B5 1건' in md and '근거 원문과 다름' in md
    assert '비용 0원(체험 — 장부에 적지 않음)' in md
    assert '여기서 멈춰도 됩니다' not in md
    assert md.rstrip().splitlines()[-1].startswith('다음 할 일:')
    assert not (tmp_path / 'data' / 'ledger').exists()


def test_saved_markdown_keeps_recorded_fix_reason(tmp_path, monkeypatch):
    from pp import case, review_export
    monkeypatch.setenv('PP_LLM_PROVIDER', 'mock')
    monkeypatch.setenv('PP_DATA_DIR', str(tmp_path / 'data'))
    case_id, original = case.create('접수는 창구에서 받습니다.', PUBLIC)
    with case.locked(case_id) as record:
        record.add_version('접수는 창구에서 받습니다.', parent_id=original,
            changes=[dict(source='fix:1', op='replace', status='stale', from_lines=['L001'], to_lines=[],
                          reason='담당자가 이 줄을 이미 고쳤으므로 번호를 확인하세요')])
    result = review_export.save_case(case_id, str(tmp_path / 'saved'))
    md = next(Path(p).read_text() for p in result['paths'] if p.endswith('.md'))
    assert '담당자가 이 줄을 이미 고쳤으므로 번호를 확인하세요' in md
