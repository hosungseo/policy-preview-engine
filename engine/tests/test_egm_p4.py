"""P4 fix operations, replay, release lineage and synthetic B5 integration."""
from copy import deepcopy
import os
from pathlib import Path
import socket

import pytest

from pp import case, fixes, intent_check, lines, mcp_setup, review_lenses, service
from test_egm_mock_e2e import PUBLIC, offline_env  # noqa: F401


@pytest.fixture(autouse=True)
def offline(offline_env, monkeypatch):
    def forbidden(*a, **k):
        pytest.fail('network/provider forbidden in free P4 tools')
    monkeypatch.setattr(socket.socket, 'connect', forbidden)
    monkeypatch.setattr(socket, 'create_connection', forbidden)
    monkeypatch.setattr(service, '_api_transport', forbidden)


def install(text, proposals, *, candidates=None, law=False):
    cid, vid = case.create(text, PUBLIC)
    rows = lines.split(text)
    findings = []
    for i, fix in enumerate(proposals, 1):
        line = fix.get('line', fix.get('after', fix.get('from', 'L001')))
        finding = dict(number='법2' if law else i, severity='block' if law else 'fix', code='B5' if law else None,
            spans=[dict(start=line, end=line, quote=next(r['text'] for r in rows if r['n'] == line), verified=True)],
            fix=deepcopy(fix), fix_status='law_basis' if law else review_lenses.fix_status(fix, rows),
            problem='안내 순서를 확인하세요.', reason='공개된 가상 문안입니다.',
            candidates=candidates.get(i, []) if isinstance(candidates, dict) else candidates or [])
        findings.append(finding)
    with case.locked(cid) as record:
        rid = cid + ('.law1' if law else '.rev1')
        result = dict(schema='pp.lawcheck/1' if law else 'pp.review/1', id=rid, case_id=cid, version_id=vid,
                      findings=findings, full_pass=not law, status='completed', mode='mock')
        if law:
            result['claims'] = result.pop('findings')
        record.put(result)
        record.data['law_checks' if law else 'reviews'].append(dict(id=rid, version_id=vid, full_pass=not law, number_range=[1, len(findings)]))
    return cid, vid, rid


def apply(rid, **kwargs):
    return fixes.apply_fixes(rid, **kwargs)


@pytest.mark.parametrize('fix,expected', [
    (dict(op='insert', after='L001', text='□ 연휴'), 'needs_staff'),
    (dict(op='insert', after='L001', text='□ 방법'), 'ready'),
    (dict(op='insert', after='L001', text='□ 무료 접수'), 'needs_staff'),
    (dict(op='insert', after='L001', text='신청하면 지원합니다.'), 'policy_change'),
    (dict(op='insert', after='L001', text='□ 정원 2명'), 'policy_change'),
    (dict(op='replace', line='L002', from_quote='해당 서류', to='신청 서류'), 'needs_staff'),
    (dict(op='replace', line='L003', from_quote='제출하지 않으면 안 됩니다.', to='제출해야 합니다.'), 'needs_staff'),
    (dict(op='replace', line='L004', from_quote='해당 기한은 17:30', to='접수 기한은 18:00'), 'policy_change'),
    (dict(op='split', line='L001', parts=['접수는 창구에서 진행합니다.', '신청서를 제출합니다.']), 'ready'),
    (dict(op='split', line='L001', parts=['접수는 무료입니다.', '신청서를 제출합니다.']), 'policy_change'),
    (dict(op='insert', after='L001', text='□ 문의 ⟦휴대전화9⟧'), 'invalid'),
])
def test_five_operations_and_needs_staff_priority(fix, expected):
    rows = lines.split('접수는 창구에서 진행하고, 신청서를 제출합니다.\n해당 서류를 제출합니다.\n제출하지 않으면 안 됩니다.\n해당 기한은 17:30입니다.')
    assert review_lenses.fix_status(fix, rows) == expected


def test_insert_split_ready_and_staff_only_acceptance():
    text = '접수 안내입니다.\n해당 서류를 창구에 제출하고, 접수증을 받습니다.'
    proposals = [dict(op='insert', after='L001', text='□ 서류'),
                dict(op='replace', line='L002', from_quote='해당 서류', to='신청 서류')]
    cid, vid, rid = install(text, proposals)
    ready = apply(rid, accept='ready_all')
    assert '□ 서류' in ready['text'] and '해당 서류' in ready['text']
    staff = apply(rid, accept=[2])
    assert '신청 서류' in staff['text'] and staff['intent']['open_blocks']
    assert any(i['item_kind'] == 'marker_changed' for i in staff['intent']['items'])
    assert not (Path(os.environ['PP_DATA_DIR']) / 'ledger').exists()


def test_split_on_edited_line_is_stale():
    text = '접수는 18:00까지 진행하고, 신청서는 창구에 제출합니다.'
    fix = dict(op='split', line='L001', parts=['접수는 18:00까지 진행합니다.', '신청서는 창구에 제출합니다.'])
    cid, vid, rid = install(text, [fix])
    fixed = apply(rid, accept=[1])
    assert fixed['changes'][0]['status'] == 'applied' and fixed['intent']['open_blocks'] == 0
    edited = apply(rid, accept=[1], edited_text=text.replace('18:00', '17:30'), public_check_value=PUBLIC)
    assert edited['changes'][0]['status'] == 'stale'
    assert '17:30' in edited['text'] and '18:00' not in edited['text']
    repeated = apply(rid, accept=[1], edited_text='\n'.join(fix['parts']), public_check_value=PUBLIC)
    assert repeated['changes'][0]['status'] == 'already_applied'


def test_redo_from_drops_fix_keeps_edit():
    text = '접수는 18:00까지 진행합니다.\n신청서를 제출하여 주시기 바랍니다.\n접수증을 받아 주시기 바랍니다.'
    proposals = [dict(op='replace', line='L002', from_quote='제출하여 주시기 바랍니다.', to='제출하세요.'),
                dict(op='replace', line='L003', from_quote='받아 주시기 바랍니다.', to='받으세요.')]
    cid, vid, rid = install(text, proposals)
    human = text.replace('18:00', '17:30')
    first = apply(rid, accept=[1, 2], edited_text=human, public_check_value=PUBLIC)
    redo = apply(rid, accept=[1], redo_from=first['id'])
    assert redo['text'] == human.replace(proposals[0]['from_quote'], proposals[0]['to'])
    assert redo['parent_id'] == vid and redo['batch']['edited_input'] == human
    assert '받아 주시기 바랍니다.' in redo['text']
    with pytest.raises(mcp_setup.SetupError) as err:
        apply(rid, accept=[1], redo_from=first['id'], edited_text=human)
    assert err.value.code == 'input_rejected'


@pytest.mark.parametrize('edited,expected', [
    ('신청서를 창구에 제출하여 주시기 바랍니다.', 'applied'),
    ('오늘 신청서를 창구에 제출하여 주시기 바랍니다.', 'anchor_edited'),
    ('신청서를 창구에 제출하세요.', 'already_applied'),
    ('신청서를 창구에 내세요.', 'stale'),
])
def test_replace_merge_statuses(edited, expected):
    text = '신청서를 창구에 제출하여 주시기 바랍니다.'
    cid, vid, rid = install(text, [dict(op='replace', line='L001', from_quote='제출하여 주시기 바랍니다.', to='제출하세요.')])
    value = apply(rid, accept=[1], edited_text=edited, public_check_value=PUBLIC)
    assert value['changes'][0]['status'] == expected


def test_conflict_and_skipped_proposals_are_recorded():
    text = '접수는 17:30까지 받습니다.'
    proposals = [dict(op='replace', line='L001', from_quote='받습니다.', to='진행합니다.'),
                dict(op='replace', line='L001', from_quote='접수는', to='신청은'),
                dict(op='replace', line='L001', from_quote='17:30', to='18:00'),
                dict(op='replace', line='L001', from_quote='없는 말', to='안내'), dict(op='none')]
    cid, vid, rid = install(text, proposals)
    value = apply(rid, accept=[1, 2, 3, 4, 5])
    assert [c['status'] for c in value['changes']] == ['applied', 'conflict', 'skipped_policy_change', 'skipped_invalid', 'skipped_none']
    assert all(c.get('reason') for c in value['changes'] if c['status'] != 'applied')


def test_candidate_requires_suffix_and_accepts_selected_proposal():
    text = '신청서를 제출하여 주시기 바랍니다.'
    first = dict(op='replace', line='L001', from_quote='제출하여 주시기 바랍니다.', to='제출하세요.')
    second = {**first, 'to': '제출해 주세요.'}
    cid, vid, rid = install(text, [first], candidates=[first, second])
    with pytest.raises(mcp_setup.SetupError) as err:
        apply(rid, accept=[1])
    assert err.value.code == 'input_rejected'
    value = apply(rid, accept=['1b'])
    assert value['text'].endswith('제출해 주세요.') and value['batch']['accepted'] == ['1b']


def test_release_carries_by_item_id_across_line_moves_but_not_new_change():
    original = '접수 안내입니다.\n첫 접수는 17:30까지입니다.\n다른 접수는 18:00까지입니다.'
    cid, vid = case.create(original, PUBLIC)
    with case.locked(cid) as record:
        first = record.add_version(original.replace('첫 접수는 17:30', '첫 접수는 18:00'), parent_id=vid,
            edited_lines=[dict(base_line='L002', new_line='L002', kind='changed')], public_check=PUBLIC)
        result = fixes.add_intent(record, first)
    item = result['items'][0]
    assert item['source'] == 'edited' and item['allowed_release'] == ['intended', 'dept_confirmed']
    released = fixes.check_intent(first['id'], [dict(item_id=item['item_id'], kind='intended', reason='원문에 있는 다른 시각으로 통일')])
    with case.locked(cid) as record:
        moved = record.add_version('첫 접수는 18:00까지입니다.\n접수 안내입니다.\n다른 접수는 18:00까지입니다.', parent_id=first['id'])
        result = fixes.add_intent(record, moved)
    carried = next(i for i in result['items'] if i['item_id'] == item['item_id'])
    assert carried['release']['carried_from'] == first['id'] and carried['source'] == 'edited'
    with case.locked(cid) as record:
        new = record.add_version(moved['text'].replace('첫 접수는 18:00', '첫 접수는 19:00'), parent_id=moved['id'],
            edited_lines=[dict(base_line='L001', new_line='L001', kind='changed')])
        result = fixes.add_intent(record, new)
    assert result['open_blocks'] and all(not i['release'] for i in result['items'] if i['severity'] == 'block')


def test_new_sentence_release_id_is_context_and_occurrence_sensitive():
    original = '첫 안내입니다.\n둘째 안내입니다.'
    a = intent_check.compare(original, '첫 안내입니다.\n새 설명 문장입니다.\n둘째 안내입니다.')
    b = intent_check.compare(original, '첫 안내입니다.\n둘째 안내입니다.\n새 설명 문장입니다.\n새 설명 문장입니다.')
    ids = [i['item_id'] for i in a['items'] + b['items'] if i['item_kind'] == 'new_sentence']
    assert len(set(ids)) == 3


def test_apply_law_basis_replace_synthetic():
    text = '접수 기간은 30일입니다.\n이전 기준은 15일입니다.'
    cid, vid, rid = install(text, [dict(op='replace', line='L001', from_quote='30일', to='15일')], law=True)
    fixed = apply(rid, accept=['법2'])
    assert '접수 기간은 15일' in fixed['text'] and fixed['changes'][0]['source'] == 'law:법2'
    item = next(i for i in fixed['intent']['items'] if i['category'] == 'period')
    assert item['source'] == 'law:법2' and item['new_value_in_original']
    assert item['allowed_release'] == ['dept_confirmed']
    with pytest.raises(mcp_setup.SetupError) as err:
        fixes.check_intent(fixed['id'], [dict(item_id=item['item_id'], kind='intended', reason='법령 기준에 맞춘 변경입니다')])
    assert err.value.code == 'release_rejected'
    value = fixes.check_intent(fixed['id'], [dict(item_id=item['item_id'], kind='dept_confirmed', reason='소관 부서가 최신 기준을 확인함')])
    assert value['open_blocks'] == 0


def test_case_state_b5_reopens_when_descendant_reverts():
    text = '접수 기간은 30일입니다.\n이전 기준은 15일입니다.'
    cid, vid, lawid = install(text, [dict(op='replace', line='L001', from_quote='30일', to='15일')], law=True)
    fixed = apply(lawid, accept=['법2'])
    def reviewed(record, version):
        rid = cid + '.rev' + str(len(record.data['reviews']) + 1)
        record.put(dict(schema='pp.review/1', id=rid, version_id=version, findings=[]))
        record.data['reviews'].append(dict(id=rid, version_id=version, full_pass=True))
        record.data['intents'].append(dict(id=cid + '.int999', version_id=version, open_blocks=0))
    with case.locked(cid) as record:
        good = record.add_version(fixed['text'], parent_id=fixed['id'])
        reviewed(record, good['id'])
    assert case.load(cid)['state']['stop'] == 'may_stop'
    with case.locked(cid) as record:
        bad = record.add_version(text, parent_id=good['id'])
        reviewed(record, bad['id'])
    assert case.load(cid)['state']['stop'] == 'continue'
    with case.locked(cid) as record:
        redo = record.add_version(text, parent_id=vid)
        reviewed(record, redo['id'])
    assert case.load(cid)['state']['stop'] == 'continue'
    with pytest.raises(mcp_setup.SetupError) as err:
        apply(lawid, reject=[dict(number='법2', reason='담당자가 기존 기준을 확인함')])
    assert err.value.code == 'decision_rejected'
    # A rejection attached to a source version is effective along its descendant lineage.
    apply(lawid, reject=[dict(number='법2', reason='담당자가 기존 기준을 확인함', dept_confirmed=True)])
    assert case.load(cid)['state']['stop'] == 'may_stop'


def test_law_release_cannot_inherit_prior_intended_release():
    text = '접수 기간은 30일입니다.\n다른 기간은 15일입니다.'
    cid, vid, lawid = install(text, [dict(op='replace', line='L001', from_quote='30일', to='15일')], law=True)
    with case.locked(cid) as record:
        human = record.add_version(text.replace('30일', '15일'), parent_id=vid,
            edited_lines=[dict(base_line='L001', new_line='L001', kind='changed')])
        check = fixes.add_intent(record, human)
    item = next(i for i in check['items'] if i['category'] == 'period')
    fixes.check_intent(human['id'], [dict(item_id=item['item_id'], kind='intended', reason='원문에 있는 다른 기간으로 통일')])
    law = apply(lawid, accept=['법2'])
    check = law['intent']
    item = next(i for i in check['items'] if i['category'] == 'period')
    assert not item['release'] and item['allowed_release'] == ['dept_confirmed']


def test_version_summary_counts_merge_statuses_before_explanation():
    from pp import summary_card
    text = '신청서를 제출하여 주시기 바랍니다.'
    cid, vid, rid = install(text, [dict(op='replace', line='L001', from_quote='제출하여 주시기 바랍니다.', to='제출하세요.')])
    version = apply(rid, accept=[1])
    summary = summary_card.review_response(version)['summary']['text']
    assert '적용 1건' in summary
    assert summary.index('적용 1건') < summary.index(intent_check.NOTICE)


def test_released_summary_names_user_reason_and_audit_is_private():
    from pp import summary_card
    text = '접수는 17:30까지입니다.\n다른 접수는 18:00까지입니다.'
    cid, vid = case.create(text, PUBLIC)
    with case.locked(cid) as record:
        version = record.add_version(text.replace('접수는 17:30', '접수는 18:00'), parent_id=vid,
                                     edited_lines=[dict(base_line='L001', new_line='L001', kind='changed')])
        result = fixes.add_intent(record, version)
    result = fixes.check_intent(version['id'], [dict(item_id=result['items'][0]['item_id'], kind='intended', reason='원문에 있는 다른 시각으로 통일')])
    assert '해제 1건: 사용자가 이유를 남김' in summary_card.review_response(result)['summary']['text']
    path = case.folder(cid) / 'releases.jsonl'
    assert path.is_file() and path.stat().st_mode & 0o777 == 0o600


def test_insert_already_applied_and_stale_never_duplicates():
    text = '접수 안내입니다.\n신청서를 창구에 제출합니다.'
    cid, vid, rid = install(text, [dict(op='insert', after='L001', text='□ 방법')])
    already = apply(rid, accept=[1], edited_text='접수 안내입니다.\n□ 방법\n신청서를 창구에 제출합니다.', public_check_value=PUBLIC)
    assert already['changes'][0]['status'] == 'already_applied' and already['text'].count('□ 방법') == 1
    stale = apply(rid, accept=[1], edited_text='신청서를 창구에 제출합니다.', public_check_value=PUBLIC)
    assert stale['changes'][0]['status'] == 'stale' and '□ 방법' not in stale['text']


def test_ready_all_records_skipped_candidate_and_does_not_accept_it():
    text = '신청서를 제출하여 주시기 바랍니다.\n접수증을 받아 주시기 바랍니다.'
    first = dict(op='replace', line='L001', from_quote='제출하여 주시기 바랍니다.', to='제출하세요.')
    cid, vid, rid = install(text, [first, dict(op='replace', line='L002', from_quote='받아 주시기 바랍니다.', to='받으세요.')],
                            candidates={1: [first, {**first, 'to': '제출해 주세요.'}]})
    version = apply(rid, accept='ready_all')
    assert any(c['status'] == 'skipped_candidate' for c in version['changes'])
    assert version['batch']['accepted'] == [2]
    assert '제출하여 주시기 바랍니다.' in version['text']


def test_law_value_source_survives_cosmetic_descendant_edit():
    text = '접수 기간은 30일입니다.\n다른 기간은 15일입니다.'
    cid, vid, lawid = install(text, [dict(op='replace', line='L001', from_quote='30일', to='15일')], law=True)
    corrected = apply(lawid, accept=['법2'])
    with case.locked(cid) as record:
        child = record.add_version(corrected['text'].replace('접수 기간은', '접수 기한은'), parent_id=corrected['id'],
            edited_lines=[dict(base_line='L001', new_line='L001', kind='changed')])
        result = fixes.add_intent(record, child)
    item = next(i for i in result['items'] if i['category'] == 'period')
    assert item['source'] == 'law:법2' and item['allowed_release'] == ['dept_confirmed']
    with pytest.raises(mcp_setup.SetupError) as err:
        fixes.check_intent(child['id'], [dict(item_id=item['item_id'], kind='intended', reason='원문에 있는 다른 기간으로 통일')])
    assert err.value.code == 'release_rejected'


@pytest.mark.parametrize('revised,open_b5', [
    ('이전 기준은 30일입니다.\n접수 기간은 15일입니다.', 0),
    ('이전 기준은 30일입니다.', 1),
    ('접수 기간은 20일입니다.\n이전 기준은 30일입니다.', 1),
])
def test_b5_follows_corrected_line_and_never_borrows_another_line(revised, open_b5):
    text = '접수 기간은 30일입니다.\n이전 기준은 30일입니다.'
    cid, vid, lawid = install(text, [dict(op='replace', line='L001', from_quote='30일', to='15일')], law=True)
    corrected = apply(lawid, accept=['법2'])
    with case.locked(cid) as record:
        child = record.add_version(revised, parent_id=corrected['id'])
    assert case.load(cid)['state']['open_b5'] == open_b5


@pytest.mark.parametrize('module', [lines, intent_check])
def test_rule_change_requires_fresh_estimate(module, monkeypatch):
    from pp.jobs import Jobs
    jobs = Jobs()
    try:
        quote = jobs.estimate('신청서를 창구에 제출합니다.', kind='review', public_check=PUBLIC)
        monkeypatch.setattr(module, 'RULE', module.RULE + '-changed')
        with pytest.raises(service.RequestError):
            jobs.start_planned(plan_id=quote['plan_id'])
    finally:
        jobs.close()


@pytest.mark.parametrize('module', [lines, intent_check])
def test_review_input_fingerprint_tracks_mechanical_rule_version(module, monkeypatch):
    from pp import mock  # noqa: F401
    version = dict(lines=lines.split('신청서를 창구에 제출합니다.'))
    before = review_lenses.run(version, ['plain'], service.normalize_limits())['input_hash']
    monkeypatch.setattr(module, 'RULE', module.RULE + '-changed')
    after = review_lenses.run(version, ['plain'], service.normalize_limits())['input_hash']
    assert before != after


def test_same_line_fix_order_is_numeric_not_lexical():
    text = '신청서를 제출하여 주시기 바랍니다.'
    proposal = dict(op='replace', line='L001', from_quote='제출하여 주시기 바랍니다.', to='제출하세요.')
    cid, vid, rid = install(text, [deepcopy(proposal) for _ in range(10)])
    version = apply(rid, accept=[10, 2])
    assert [c['source'] for c in version['changes']] == ['fix:2', 'fix:10']
    assert [c['status'] for c in version['changes']] == ['applied', 'conflict']


@pytest.mark.parametrize('heading,status', [('□ δοκιμή', 'needs_staff'), ('가. 서류', 'ready'), ('Ⅱ. 서류', 'ready')])
def test_insert_words_include_unicode_but_exclude_heading_markers(heading, status):
    rows = lines.split('접수 안내입니다.\n신청서를 제출합니다.')
    assert review_lenses.fix_status(dict(op='insert', after='L001', text=heading), rows) == status


@pytest.mark.parametrize('fix', [
    dict(op='replace', line='L001', from_quote='제출하고,', to='제출합니다.\n안내합니다.'),
    dict(op='insert', after='L001', text='□ 방법\n□ 서류'),
    dict(op='split', line='L001', parts=['신청서를\n제출합니다.', '접수증을 받습니다.']),
])
def test_fix_fields_cannot_hide_extra_output_lines(fix):
    rows = lines.split('신청서를 제출하고, 접수증을 받습니다.')
    assert review_lenses.fix_status(fix, rows) == 'invalid'
