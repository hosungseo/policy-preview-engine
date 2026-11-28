"""Explicit file export: retain the complete public result, never overwrite files."""
import json
import os
from pathlib import Path

from . import service, public_rules


def save_case(value, path=None):
    from . import case, summary_card, mcp_copy
    from datetime import datetime
    case_id = case.identity(value)[0]
    try:
        with case.locked(case_id) as record:
            record.update_state()
            index = record.data
            artifacts = {row["id"]: record.artifact(row["id"]) for key in ("versions", "reviews", "intents", "law_checks") for row in index[key]}
            from . import monthly, recipients, mcp_setup
            audit = record.directory / 'releases.jsonl'
            data = dict(case=index, artifacts=artifacts, human_check="실제 사람 확인 전",
                        releases=[json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()] if audit.exists() else [],
                        recipients=recipients.review(index['mode'] == 'mock'), legal_notice=mcp_copy.REVIEW_LEGAL_NOTICE)
            for artifact in artifacts.values():
                for recipient in artifact.get('recipients', []):
                    if recipient not in data['recipients']:
                        data['recipients'].append(recipient)
        try:
            data['ledger'] = monthly.status()
            data['caps'] = monthly.settings()
        except mcp_setup.SetupError:
            data['ledger'] = {'notice': '장부를 읽지 못했습니다. 설치 담당자 확인이 필요합니다.'}
            data['caps'] = {}
        directory = Path(path).expanduser() if path else Path.home() / "Documents" / "백번미리묻다"
        if not directory.is_absolute():
            directory = Path.home() / directory
        directory.mkdir(parents=True, exist_ok=True)
        stem = f"{case_id}-v{len(index['versions']) - 1}-{datetime.now():%Y%m%d-%H%M}"
        ordinal = 1
        markdown = presentation(data)
        while True:
            name = stem + (f"-{ordinal}" if ordinal > 1 else "")
            targets = [directory / (name + suffix) for suffix in (".json", ".md")]
            created = []
            try:
                for target, content in zip(targets, [json.dumps(data, ensure_ascii=False, indent=2) + "\n", "\n".join(markdown) + "\n"]):
                    fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    created.append(target)
                    with os.fdopen(fd, "w", encoding="utf-8") as stream:
                        stream.write(content)
                        stream.flush()
                        os.fsync(stream.fileno())
                break
            except FileExistsError:
                for target in created:
                    target.unlink()
                ordinal += 1
        return summary_card.review_response(dict(id=case_id, saved=True, paths=[str(t.absolute()) for t in targets], mode=index["mode"]))
    except (OSError, ValueError, TypeError):
        raise service.RequestError("결과 파일을 저장하지 못했습니다.", "save_failed") from None


def save(state: dict, path: str | None = None) -> dict:
    if state.get('status') != 'completed':
        raise service.RequestError('완료된 결과만 저장할 수 있습니다. get_run으로 진행 상태를 확인하세요.')
    try:
        home = Path.home()
        if path is None:
            target = home / 'Documents' / '백번미리묻다' / f"{state['id']}.json"
        else:
            if not isinstance(path, str) or not path.strip():
                raise ValueError('empty path')
            target = Path(path).expanduser()
            if not target.is_absolute():
                target = home / target
        target = target.absolute()
        target.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation rejects existing files and symlinks without touching their contents.
        with target.open('x', encoding='utf-8') as stream:
            json.dump(state['result'], stream, ensure_ascii=False, indent=2)
            stream.write('\n')
    except (OSError, ValueError, TypeError):
        raise service.RequestError('결과 파일을 저장하지 못했습니다.', 'save_failed') from None
    return {'id': state['id'], 'saved': True, 'path': str(target.absolute()),
            'format': state['result']['schema'], 'notice': state['result'].get('notice'),
            'legal_notice': state['result'].get('legal_notice'),
            'message': '고지·출처·영수증·실행 기록을 포함한 전체 결과를 저장했습니다.'}


FIX_STATUSES = {
    'applied': '적용', 'anchor_edited': '다시 붙임', 'already_applied': '이미 고침',
    'stale': '원문이 바뀌어 못 붙임', 'conflict': '앞서 고친 줄과 충돌',
    'skipped_policy_change': '정책 내용을 바꾸는 제안 제외', 'skipped_invalid': '적용 불가',
    'skipped_none': '고칠 문구 없음', 'skipped_candidate': '후보를 고르지 않아 제외',
}


def _plain(value):
    """Escape untrusted artifact prose rather than interpreting it as Markdown or HTML."""
    import html
    import re
    return re.sub(r'([\\`*_{}\[\]()#+.!|>~-])', r'\\\1', html.escape(str(value))).replace('\n', ' / ')


SEVERITIES = {'block': '막아야 할 것', 'fix': '고치면 좋은 것', 'nice': '있으면 좋은 것'}
FIX_LABELS = {'ready': '자동 적용 가능', 'needs_staff': '담당자가 번호로 직접 받기',
              'law_basis': '근거 대조 문안(담당자 확인)', 'policy_change': '정책 내용 변경(적용 제외)',
              'invalid': '적용 불가', 'none': '고칠 문구 없음'}
CATEGORIES = dict(zip(('date', 'time', 'range', 'period', 'money', 'ratio', 'age', 'quantity',
                      'target', 'condition', 'negation', 'obligation', 'reference', 'location'),
                     ('날짜', '시각', '범위', '기간', '금액', '비율', '나이', '수량',
                      '대상', '조건', '부정 표지', '의무 표지', '지시어', '장소·연락처')))


def _fix_text(fix):
    op = fix.get('op')
    if op == 'replace':
        return f"{_plain(fix['line'])}: {_plain(fix['from_quote'])} → {_plain(fix['to'])}"
    if op == 'move':
        return f"{_plain(fix['from'])}~{_plain(fix['to'])}를 {_plain(fix['after'])} 뒤로 옮기기"
    if op == 'insert':
        return f"{_plain(fix['after'])} 뒤에 넣기: {_plain(fix['text'])}"
    if op == 'split':
        return f"{_plain(fix['line'])} 나누기: " + ' / '.join(_plain(part) for part in fix['parts'])
    return '없음 — 담당자 판단'


def _release_text(release):
    kind = {'intended': '의도한 수정', 'dept_confirmed': '담당 부서 확인'}.get(release['kind'], '확인')
    result = f"{kind} · 사용자 이유: {_plain(release['reason'])} · 판 {_plain(release['version_id'])} · {_plain(release['at'])}"
    if release.get('carried_from'):
        result += ' · 이어 받은 원래 판 ' + _plain(release['carried_from'])
    return result


def _intent_text(item):
    before, after = item['base'], item['target']
    status = '해제' if item.get('release') else SEVERITIES[item['severity']]
    result = f"- {_plain(item['item_id'])} · {CATEGORIES.get(item['category'], '줄 보존')} · {status}: 원문 {_plain(before['line'])} {_plain(before['value'])} → 수정안 {_plain(after['line'])} {_plain(after['value'])} · 출처 {_plain(item['source'])}"
    if item.get('release'):
        result += ' · ' + _release_text(item['release'])
    return result


def presentation(data):
    from . import mcp_copy, mcp_setup, recipients
    index, artifacts = data['case'], data['artifacts']
    reviews = [artifacts[row['id']] for row in index['reviews']]
    latest = reviews[-1] if reviews else {}
    counts = latest.get('counts', {})
    current_intent = next((artifacts[r['id']] for r in reversed(index['intents'])
                           if r['version_id'] == index['state']['latest_version']), {})
    text = [mcp_copy.REVIEW_LEGAL_NOTICE, public_rules.NOTICE, '실제 사람 확인 전',
            f"막아야 할 것 {counts.get('block', 0)}건 · 고치면 좋은 것 {counts.get('fix', 0)}건 · 있으면 좋은 것 {counts.get('nice', 0)}건",
            f"판 {len(index['versions'])}개 · 검토 {len(reviews)}회 · 결정 {len(index['decisions'])}건",
            f"검토·근거의 열린 막아야 할 것 {index['state']['open_blocks']}건 · 열린 B5 {index['state']['open_b5']}건",
            f"최신 취지 확인: 열린 항목 {current_intent.get('open_blocks', 0)}건 · 해제 {current_intent.get('released_blocks', 0)}건",
            "멈춤 판단: " + ("여기서 멈춰도 됩니다" if index['state']['stop'] == 'may_stop' else "미해결 항목 또는 전체 검토가 남아 있습니다. 저장은 해결 판정이 아닙니다."),
            f"집계 기준: 마지막 검토 {latest.get('id', '없음')} · 최신 판 {index['state']['latest_version']}",
            mcp_copy.REVIEW_NOTICE, '지적 건수는 AI 검토자의 의견 수이며, 문안이 나아졌다는 측정이 아닙니다.']
    if index['mode'] == 'mock':
        text += [mcp_setup.TRIAL_NOTICE, '비용 0원(체험 — 장부에 적지 않음)']
    text += ['', '## 지적 내용']
    for reviewed in reviews:
        text += [f"### {reviewed['id']} · {reviewed['version_id']} · {'완료' if reviewed['status'] == 'completed' else '일부 미완료'}"]
        for finding in reviewed['findings']:
            text += [f"- {finding['number']}. {SEVERITIES.get(finding['severity'], '확인 필요')} · {_plain(finding.get('code') or '')} · {_plain(finding['problem'])}",
                     '  이유: ' + _plain(finding['reason']), '  고칠 문구 상태: ' + FIX_LABELS.get(finding['fix_status'], '확인 필요')]
            for span in finding['spans']:
                text.append(f"  원문 {span['start']}~{span['end']}: {_plain(span['quote'])}")
            text.append('  고칠 문구: ' + _fix_text(finding['fix']))
            for ordinal, candidate in enumerate(finding.get('candidates', [])):
                text.append(f"  후보 {finding['number']}{chr(ord('a') + ordinal)}: " + _fix_text(candidate))
        text.append(f"인용 불일치로 제외 {reviewed['dropped'].get('quote_mismatch', 0)}건 · 안전 검사로 제외 {reviewed['dropped'].get('safety', 0)}개")
    text += ['', '## 고침 상태']
    for row in index['versions']:
        version = artifacts[row['id']]
        text.append(f"### {version['id']}")
        for status, label in FIX_STATUSES.items():
            text.append(f"- {label}: {sum(c['status'] == status for c in version['changes'])}건")
        for change in version['changes']:
            text.append(f"- {_plain(change['source'])}: {FIX_STATUSES.get(change['status'], '확인 필요')} · 원래 줄 {_plain(', '.join(change.get('from_lines', [])))} → 고친 줄 {_plain(', '.join(change.get('to_lines', [])))}")
            if change.get('reason'):
                text.append('  이유: ' + _plain(change['reason']))
    text += ['', '## 취지 확인과 해제']
    for row in index['intents']:
        intent = artifacts[row['id']]
        text += [f"### {intent['id']} · {intent['target_version']}",
                 f"열린 항목 {intent['open_blocks']}건 · 해제 {intent['released_blocks']}건", _plain(intent['notice'])]
        for item in intent['items']:
            text.append(_intent_text(item))
    for release in data['releases']:
        text.append('사용자가 남긴 해제 기록: ' + _release_text(release))
    text += ['', '## 근거 차이 B5', f"최신 판에서 열린 B5 {index['state']['open_b5']}건. 후손 판에서 교정이 사라지면 다시 열립니다."]
    for row in index['law_checks']:
        checked = artifacts[row['id']]
        text += [f"### {checked['id']}"]
        for claim in checked.get('claims', []):
            text.append(f"- {_plain(claim.get('number', ''))} · {_plain(claim.get('code', ''))} · {_plain(claim.get('label', claim.get('problem', '확인 필요')))}")
            for key in ('notice_quote', 'law_quote', 'suggested_text', 'source_url'):
                if claim.get(key):
                    text.append('  ' + {'notice_quote': '공고 원문', 'law_quote': '근거 원문', 'suggested_text': '고칠 문안(예시)', 'source_url': '출처'}[key] + ': ' + _plain(claim[key]))
        if checked.get('counts'):
            text += [f"대조 주장 {checked['counts']['checked']}건 · 막아야 할 것 {checked['severity_counts']['block']}건 · 고치면 좋은 것 {checked['severity_counts']['fix']}건 · 담당자 판단 {checked['severity_counts']['staff']}건",
                     f"법령 MCP 요청 {checked['outbound']['law_mcp_calls']}회(공고와 겹치는 조회값 {checked['outbound']['notice_chars']}바이트)", checked['notice']]
            if checked.get('date_warning'):
                text.append(checked['date_warning'])
        for claim in checked.get('claims', []):
            if claim.get('warning'):
                text.append(_plain(claim['warning']))
            for split in claim.get('split', []):
                text.append('시행 구간: ' + _plain(str(split)))
    for decision in index['decisions']:
        text.append(f"받기·반박 기록: {_plain(decision['source_id'])} · {_plain(decision['number'])} · {'받음' if decision['action'] == 'accept' else '반박'} · 이유: {_plain(decision.get('reason', ''))}")
    cost, caps, ledger = index['cost'], data['caps'], data['ledger']
    text += ['', '## 지출과 상한(저장 시점)', f"이번 건 정산 {cost['settled_krw']}원 · 예약 {cost['reserved_krw']}원 · 건당 상한 {caps.get('case', '확인 필요')}원",
             f"월 상한 {caps.get('month', '확인 필요')}원 · 장부 환율 1달러 = {caps.get('rate', '확인 필요')}원"]
    month = ledger.get('this_month', {})
    if month:
        text.append(f"이번 달 정산 {month['settled_krw']}원 · 예약 {month['reserved_krw']}원 · 남은 금액 {month['remaining_krw']}원")
    text += ['예약은 청구액이 아닙니다. 실제 사용량으로 정산합니다. 같은 키를 쓰는 다른 도구와 별도 웹 서비스의 지출은 따로 확인하세요.',
             _plain(ledger.get('notice', '')), '', '## 보내는 곳', recipients.text(data['recipients']),
             '개인정보가 담긴 문안을 해외 서버로 보내면 개인정보 보호법 제28조의8(국외 이전) 요건이 따릅니다. 공무원 성명·직위 외 개인정보는 넣지 마세요.' if index['mode'] != 'mock' else '외부 전송 없음(0원 체험)',
             '', '## 확인과 출처', '공개·가상 문안과 개인정보 없음은 사용자가 확인한 기록입니다. 자동 가리기는 모든 개인정보를 찾지 못할 수 있습니다.']
    for confirmed in index['confirmations']:
        text.append(f"- 판 {_plain(confirmed['version_id'])}: 공개·가상 여부 {_plain(confirmed['text_status'])} · 미발표 결정 없음 {'확인' if confirmed['no_unannounced_decision'] else '미확인'} · 개인정보 없음 {'확인' if confirmed['no_personal_data'] else '미확인'}")
    text += ['문안·담당자 해제 이유: 사용자 제공. 검토 의견: AI 생성. 근거가 있으면 위의 출처와 원문을 함께 확인하세요.',
             mcp_copy.REVIEW_CITIZEN_CHECK, '', '## 최신 문안']
    source = artifacts[index['state']['latest_version']]['text']
    import re
    fence = '`' * max(3, max((len(m.group()) + 1 for m in re.finditer(r'`+', source)), default=3))
    text += [fence + 'text', source, fence, '', mcp_copy.REVIEW_NEXT['saved']]
    return text
