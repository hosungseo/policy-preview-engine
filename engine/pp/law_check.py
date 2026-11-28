"""Flagged law-source comparison, with machine facts ahead of interpretation."""
from dataclasses import asdict
from datetime import date, timedelta
import hashlib
import json
import math
import os
from pathlib import Path
import re

from . import budget, case, fixes, intent_check, lines, llm, mcp_setup, monthly, pii_mask, public_rules, recipients, review_safety, run_progress, service
from . import law_mcp, law_mcp_stub

ROOT = law_mcp_stub.ROOT
PIN = Path(__file__).with_name('law_check_pin.json')
LABELS = dict(correct='일치', wrong='근거 원문과 다름', conditional='조건에 따라 다름',
              needs_check='확인 필요', split_by_date='시행일에 따라 다름')
NOTICE = '이 결과는 법령 원문과의 대조이며 법률 자문이 아닙니다. 공고 전 소관 부서와 최신 원문을 확인하세요.'
JUDGE_BYTES = 41100


def verify_pin():
    root = Path(os.environ.get('PP_LAW_CHECK_DIR', ROOT))
    try:
        if mcp_setup.mock_mode() and not root.is_dir():
            raise mcp_setup.SetupError('feature_disabled', '체험 자료 없음: 소스 체크아웃에서만 됩니다')
        pins = json.loads(PIN.read_text(encoding="utf-8"))
        for name, digest in pins.items():
            if hashlib.sha256((root / name).read_bytes()).hexdigest() != digest:
                raise ValueError()
        return pins
    except (OSError, ValueError, TypeError):
        raise mcp_setup.SetupError('feature_disabled', '근거 대조 자료가 없거나 고정 해시와 다릅니다. 소스 체크아웃의 승인 자료를 확인하세요.') from None


def enabled():
    if os.environ.get('PP_EGM_LAWCHECK') != '1':
        raise mcp_setup.SetupError('feature_disabled')
    verify_pin()


def system(task, mock=False):
    if mock:
        return '공개 시험 자료를 다시 들려주는 모의 처리입니다.'
    root = Path(os.environ.get('PP_LAW_CHECK_DIR', ROOT))
    return (root / 'prompts' / ('1-extract-claims.md' if task == 'law_extract' else '2-judge.md')).read_text(encoding="utf-8") + public_rules.SYSTEM_RULES_REVIEW


def estimate(policy_text=None, *, from_id=None, public_check=None, limits=None, lenses=None):
    enabled()
    if lenses is not None or (policy_text is None) == (from_id is None):
        raise mcp_setup.SetupError('input_rejected')
    confirmation = fixes.public_check(public_check) if public_check is not None else None
    if from_id:
        case.identity(from_id, 'v')
        with case.locked(from_id) as record:
            case.check_mode(record)
            record.check_law(from_id)
            policy_text = record.artifact(from_id, 'v')['text']
            confirmation = confirmation or record.confirmations(from_id)
    if confirmation is None:
        raise mcp_setup.SetupError('public_check_required')
    service.validate(policy_text, i_confirm_public=confirmation['i_confirm_public'])
    normalized = asdict(service.normalize_limits(limits))
    normalized['max_retries'] = min(1, normalized['max_retries'])
    normalized['max_concurrency'] = min(2, normalized['max_concurrency'])
    mock = mcp_setup.mock_mode()
    rate = (0, 0) if mock else service.model_prices()['llm']
    masked, counts, _ = pii_mask.mask(policy_text)
    payload = [system('law_extract', mock), json.dumps(dict(notice=masked), ensure_ascii=False)]
    from . import providers
    from .provider_adapters import sentence
    spec=providers.resolve_config().sentence
    extract = budget.call_reservation('law_extract', payload, rate, limits=budget.Limits(**normalized)) if mock else sentence.prepare(spec,'law_extract',*payload,budget.Limits(**normalized)).reservation
    judge = ((JUDGE_BYTES + 1024) * rate[0] + min(1000, normalized['max_output_tokens']) * rate[1]) / 1e6
    if not mock and spec.provider != 'anthropic':
        judge=sentence.prepare(spec,'law_judge','','x'*JUDGE_BYTES,budget.Limits(**normalized)).reservation
    high = math.ceil((extract + judge * 12 + 3*max(extract,judge)) * 10000) / 10000
    mid = ((sum(map(len, payload)) * rate[0] + min(700, normalized['max_output_tokens']) * rate[1]) +
           6 * (2900 * rate[0] + min(650, normalized['max_output_tokens']) * rate[1])) / 1e6
    if normalized['max_cost_usd'] < high:
        raise mcp_setup.SetupError('estimate_over_cap')
    normalized['max_cost_usd'] = high
    quote = dict(kind='law_check', mode='mock' if mock else 'real', model='mock' if mock else service.active_model(),
                 estimated_cost_usd=dict(low=mid / 2, mid=mid, high=high), estimated_seconds=dict(low=1 if mock else 30, high=1 if mock else 600),
                 masked=counts, recipients=recipients.law_check(mock), budget_limits=normalized,
                 destinations=list(dict.fromkeys(r['label'] for r in recipients.law_check(mock))), requires_consent=not mock,
                 transfer_notice='' if mock else '개인정보가 담긴 문안을 해외 서버로 보내면 개인정보 보호법 제28조의8(국외 이전) 요건이 따릅니다. 공무원 성명·직위 외 개인정보는 넣지 마세요.')
    monthly.quote(quote, high, case.identity(from_id)[0] if from_id else None)
    settings = dict(kind='law_check', policy_text=policy_text if from_id is None else None, from_id=from_id,
                    public_check=confirmation, limits=normalized, law_pin=verify_pin(), masked=counts)
    return quote, settings


def values(text):
    """Law-only extensions preserve the existing intent extractor's version contract."""
    result = []
    def add(kind, match, value):
        result.append(dict(kind=kind, value=value, raw=match.group(), start=match.start(), end=match.end()))
    patterns = [
        ('ratio', r'100\s*분의\s*(\d+(?:\.\d+)?)', lambda m: float(m[1])),
        ('ratio', r'(\d+(?:\.\d+)?)\s*(?:%|퍼센트)', lambda m: float(m[1])),
        ('multiple', r'(\d+(?:\.\d+)?)\s*배', lambda m: float(m[1])),
        ('days', r'(\d+)\s*일(?!\s*주차)', lambda m: int(m[1])),
        ('months', r'(\d+)\s*개월', lambda m: int(m[1])),
        ('hours', r'(\d+)\s*시간', lambda m: int(m[1])),
        ('people', r'(\d+)\s*명', lambda m: int(m[1])),
    ]
    for kind, pattern, normalize in patterns:
        for m in re.finditer(pattern, text):
            add(kind, m, normalize(m))
    for m in re.finditer(r'\d[\d,]*(?:\.\d+)?(?:\s*[천만억]\s*\d*[\d,]*)*\s*원', text):
        normalized = intent_check.values(m.group())['money']
        if normalized:
            number = re.search(r'\d+(?:\.\d+)?', str(normalized[0]))
            if number:
                add('money', m, float(number.group()))
    return sorted(result, key=lambda v: v['start'])


def safe_text(text, originals):
    safe = review_safety.inspect_text(text, originals=originals)[0]
    allowed = {(v['kind'], v['value']) for original in originals for v in values(original)}
    if any((v['kind'], v['value']) not in allowed for v in values(safe)):
        return ''
    if any(word in safe for word in ('틀림', '위법', '무효', '오류')):
        return ''
    return safe


def fix_adapter(rows, claim, old, new, judged_by):
    none = dict(op='none')
    if judged_by != 'machine' or '\n' in claim or not old or not new:
        return none
    original, replacement = values(old), values(new)
    if len(original) != 1 or len(replacement) != 1 or original[0]['kind'] != replacement[0]['kind']:
        return none
    if old != original[0]['raw'] or new != replacement[0]['raw']:
        return none
    plain = lambda s: s.replace('**', '').replace('__', '')
    found = [r for r in rows if plain(claim) in plain(r['text'])]
    if len(found) != 1 or plain(found[0]['text']).count(plain(claim)) != 1 or found[0]['text'].count(old) != 1:
        return none
    value = replacement[0]['value']
    if original[0]['kind'] == 'ratio' and old.endswith(('%', '퍼센트')):
        new = f'{value:g}' + ('%' if old.endswith('%') else '퍼센트')
    elif original[0]['kind'] == 'money' and ',' in old:
        new = f'{value:,.0f}원'
    return dict(op='replace', line=found[0]['n'], from_quote=old, to=new)


def parse_ref(text):
    return law_mcp_stub.reference(text)


def node_matches(node, ref):
    if not node.get('text') or node['text'] == '내용_없음' or '삭제' == node['text'].strip():
        return False
    parsed = parse_ref(node.get('ref', ''))
    return all(not ref.get(k) or ref[k] == parsed[k] for k in ('article', 'paragraph', 'item', 'table', 'mok'))


def machine(claim, nodes):
    selected = [n for n in nodes if not n.get('context')]
    if not selected or any(n.get('text') == '내용_없음' for n in nodes):
        return dict(node_found=False, value_found=None, matched_values=[], decisive='needs_check')
    original = values(claim['text'])
    def annotated(text):
        return [dict(v, operator=operator(text, v)) for v in values(text)]
    original = annotated(claim['text'])
    target = [v for node in selected for v in annotated(node['text'])]
    # Ordinances set actual values; the upper law is only its bound.
    ordinance = [v for n in selected if n['kind'] == 'ordinance' for v in annotated(n['text'])]
    if ordinance:
        target = ordinance
    found = bool(original) and all(any(a['kind'] == b['kind'] and a['value'] == b['value'] and a['operator'] == b['operator'] for b in target) for a in original)
    condition = any(re.search(r'공동|비고|다만|경우|한하여|조건|제외|단서', n['text']) for n in nodes)
    # These are facts only; target/qualification/obligation always require interpretation.
    semantic = bool(re.search(r'특별승진|특별승급|대상|자격|합산|면제|하여야|해야', claim['text']))
    decisive = 'correct' if found and not condition and not semantic else None
    mismatches = [(a, [b for b in target if b['kind'] == a['kind']]) for a in original
                  if not any(a['kind'] == b['kind'] and a['value'] == b['value'] for b in target)]
    correction = None
    if len(mismatches) == 1 and len(original) == 1:
        old, candidates = mismatches[0]
        unique = {(v['kind'], v['value']): v for v in candidates}
        if len(unique) == 1 and all(v['operator'] == old['operator'] for v in candidates):
            correction = old['raw'], next(iter(unique.values()))['raw']
    return dict(node_found=True, value_found=found if original else None,
                matched_values=[v['raw'] for v in target], decisive=decisive, correction=correction, condition=condition)


def operator(text, value):
    before, after = text[max(0, value['start'] - 4):value['start']], text[value['end']:value['end'] + 4]
    if re.match(r'\s*(이상|초과)', after) or before.endswith('최소 '):
        return '>' if re.match(r'\s*초과', after) else '>='
    if re.match(r'\s*(이하|이내|미만)', after) or re.search(r'최대\s*$', before):
        return '<' if re.match(r'\s*미만', after) else '<='
    return 'exact'


def resolve_period(period, text, checked_on):
    """Receipt dates never select a substantive benefit/sanction standard."""
    sanction = bool(re.search('과태료|제재|이행강제금|위반', text))
    marker = r'(?:위반|행위)(?:일|일자)' if sanction else r'(?:지급|처분)(?:예정)?(?:일|일자)'
    match = re.search(marker + r'\s*[:：]?\s*(\d{4})[.년/-]\s*(\d{1,2})[.월/-]\s*(\d{1,2})', text)
    if match:
        try:
            value = date(*map(int, match.groups())).isoformat()
            return {'from': value, 'to': value, 'action': '처분'}, ''
        except ValueError:
            pass
    if period and period.get('from') and period.get('to'):
        return period, '적용 시점은 처분·지급일 또는 위반행위일과 부칙을 소관 부서에서 확인하세요.'
    dates = [v for v in intent_check.values(text)['date'] if re.fullmatch(r'\d{4}-\d{2}-\d{2}', v)]
    if dates:
        return {'from': min(dates), 'to': max(dates), 'action': '기타'}, '문안의 날짜 범위입니다. 접수일로 적용 기준을 고르지 않으며 소관 부서 확인이 필요합니다.'
    return {'from': checked_on, 'to': checked_on, 'action': '처분'}, '적용 기간이 없어 대조일 기준입니다. 처분·지급일 또는 위반행위일과 부칙은 소관 부서 확인이 필요합니다.'


def effective_scope(nodes, period):
    if not period or not period.get('from') or not period.get('to'):
        return nodes
    result = []
    for ref in {n['ref'] for n in nodes}:
        group = [n for n in nodes if n['ref'] == ref and n.get('effective', '') <= period['to']]
        before = [n.get('effective', '') for n in group if n.get('effective', '') <= period['from']]
        baseline = max(before, default='')
        result.extend(n for n in group if n.get('effective', '') >= baseline)
    return result


def validate_extract(data):
    if not isinstance(data, dict) or not isinstance(data.get('claims'), list) or len(data['claims']) > 12:
        raise ValueError('law_extract_invalid')
    result = []
    for i, claim in enumerate(data['claims']):
        if not isinstance(claim, dict) or not isinstance(claim.get('text'), str) or not claim['text'] or len(claim['text']) > 30000:
            raise ValueError('law_extract_invalid')
        refs = claim.get('law_refs')
        if not isinstance(refs, list) or len(refs) > 12:
            raise ValueError('law_extract_invalid')
        clean = []
        for ref in refs:
            if not isinstance(ref, dict) or ref.get('type') not in {'law', 'ordinance'} or not isinstance(ref.get('name'), str):
                raise ValueError('law_extract_invalid')
            clean.append({k: ref.get(k) for k in ('type', 'name', 'article', 'paragraph', 'item', 'table', 'mok')})
            if any(v is not None and not isinstance(v, str) for v in clean[-1].values()):
                raise ValueError('law_extract_invalid')
        result.append(dict(id=str(claim.get('id', f'c{i+1}'))[:80], text=claim['text'], law_refs=clean,
                           affects_public=claim.get('affects_public') is True, values=[], conditions=[], subject=''))
    period = data.get('notice_period')
    if period is not None:
        if not isinstance(period, dict):
            raise ValueError('law_period_invalid')
        period = {k: period.get(k) for k in ('from', 'to', 'action')}
        for key in ('from', 'to'):
            if period[key] is not None:
                date.fromisoformat(period[key])
        if period['action'] not in {'접수', '신청', '납부', '처분', '기타', None}:
            raise ValueError('law_period_invalid')
    return dict(notice_period=period, claims=result)


def validate_judge(data):
    if not isinstance(data, dict) or data.get('code') not in LABELS:
        raise ValueError('law_judge_invalid')
    result = dict(code=data['code'])
    for key in ('reason',):
        if not isinstance(data.get(key), str) or len(data[key]) > 3000:
            raise ValueError('law_judge_invalid')
        result[key] = data[key]
    for key in ('conditions', 'suggested_text'):
        value = data.get(key, [])
        if not isinstance(value, list) or len(value) > 12 or any(not isinstance(v, str) or len(v) > 3000 for v in value):
            raise ValueError('law_judge_invalid')
        result[key] = value
    result['basis'] = []
    if not isinstance(data.get('basis'), list) or len(data['basis']) > 24:
        raise ValueError('law_judge_invalid')
    for row in data['basis']:
        if not isinstance(row, dict) or any(not isinstance(row.get(k), str) or len(row[k]) > 12000 for k in ('ref', 'quote')):
            raise ValueError('law_judge_invalid')
        result['basis'].append({k: row[k] for k in ('ref', 'quote')})
    split = data.get('split', [])
    if not isinstance(split, list) or len(split) > 12:
        raise ValueError('law_judge_invalid')
    result['split'] = []
    for row in split:
        if not isinstance(row, dict) or row.get('code') not in {*LABELS, 'correct_range'}:
            raise ValueError('law_judge_invalid')
        if not isinstance(row.get('quote'), str) or len(row['quote']) > 12000:
            raise ValueError('law_judge_invalid')
        for key in ('from', 'until'):
            if row.get(key) is not None:
                if not isinstance(row[key], str):
                    raise ValueError('law_judge_invalid')
                date.fromisoformat(row[key])
        result['split'].append({k: row.get(k) for k in ('from', 'until', 'code', 'quote')})
    return result


def _no(value):
    match = re.search(r'\d+(?:의\d+)?', value or '')
    return match.group() if match else None


def model_timeout(client):
    remaining = law_mcp.RUN_SECONDS - (client.clock() - client.started)
    if remaining <= 10:
        raise law_mcp.LookupFailed('law_runtime_limit')
    # Two possible attempts plus the shared JSON caller's retry delays fit the run.
    return min(60, (remaining - 10) / 2)


def fetch(client, claim, checked_on):
    nodes, sources, upcoming, absent = [], [], [], False
    for ref in claim['law_refs']:
        name, kind = ref['name'], ref['type']
        client.guard.names.add(name)
        hits = client.call('search_ordinances' if kind == 'ordinance' else 'search_law_name', query=name).get('hits', [])
        hit = next((h for h in hits if h.get('name') == name and re.fullmatch(r'\d{1,12}', h.get('mst', '')) and re.fullmatch(r'\d{8}', h.get('ef_yd', ''))), None)
        if not hit:
            absent = True
            continue
        serial = hit['mst']
        client.guard.serials.add(serial)
        changes = client.call('get_upcoming_changes', mst=serial).get('upcoming', []) if kind == 'law' else []
        upcoming.extend(changes)
        client.call('compare_ordinance_with_law' if kind == 'ordinance' else 'get_article_list', mst=serial)
        no = _no(ref.get('table') or ref.get('article'))
        if not no:
            absent = True
            continue
        tool = 'get_attached_form' if ref.get('table') and kind == 'law' else 'get_ordinance' if kind == 'ordinance' else 'get_article'
        received = client.call(tool, mst=serial, no=no).get('nodes', [])
        selected = [n for n in received if node_matches(n, ref)]
        if not selected and ref.get('paragraph') and kind == 'law':
            args = dict(mst=serial, no=no, date=checked_on.replace('-', ''), hang=_no(ref['paragraph']))
            if ref.get('item'):
                args['ho'] = _no(ref['item'])
            if ref.get('mok'):
                args['mok'] = ref['mok']
            selected = [n for n in client.call('get_law_as_of_date', **args).get('nodes', []) if node_matches(n, ref)]
        if not selected and any(n.get('text') == '내용_없음' for n in received):
            selected = received
        # Retain exceptions/notes from this article, never adjacent table rows.
        context = [dict(n, context=True) for n in received if n not in selected and
                   (not ref.get('table') or n.get('kind') == 'table_note')]
        required_kinds = {v['kind'] for v in values(claim['text'])}
        available_kinds = {v['kind'] for n in selected for v in values(n['text'])}
        table = next((m.group(1) for n in selected if (m := re.search(r'별표\s*(\d+)', n['text']))), None)
        if table and required_kinds - available_kinds:
            attached = client.call('get_ordinance' if kind == 'ordinance' else 'get_attached_form', mst=serial, no=table).get('nodes', [])
            table_nodes = [n for n in attached if n.get('kind') in {'table_row', 'table_note'}]
            if not table_nodes:
                selected = []
                absent = True
            else:
                selected.extend(table_nodes)
        for change in changes:
            effective = change.get('ef_yd', '')
            if re.fullmatch(r'\d{8}', effective):
                before = (date.fromisoformat(f'{effective[:4]}-{effective[4:6]}-{effective[6:]}') - timedelta(days=1)).strftime('%Y%m%d')
                for when in (before, effective):
                    selected.extend(n for n in client.call('get_law_as_of_date', mst=serial, no=no, date=when).get('nodes', []) if node_matches(n, ref))
        nodes.extend(selected + context)
        sources.append(dict(name=name, mst=serial, ef_yd=hit['ef_yd'], upcoming=changes,
                            **({'ordinance_serial': serial} if kind == 'ordinance' else {})))
        if not selected:
            absent = True
    unique = {(n['ref'], n.get('effective'), n.get('text')): n for n in nodes}
    return list(unique.values()), sources, upcoming, absent


def _verified_basis(client, citations, nodes):
    result = []
    for cited in citations:
        node = next((n for n in nodes if n['ref'] == cited['ref'] and cited['quote'] and cited['quote'] in n['text']), None)
        if node is None or node['text'] == '내용_없음':
            continue
        if review_safety.inspect_text(cited['quote'], verbatim=True)[1]:
            continue
        verified = node['kind'] == 'ordinance'
        if not verified:
            # Build from looked-up law name and parsed node numbers; never model prose.
            parsed = parse_ref(node['ref'])
            name = next((name for name in sorted(client.guard.names, key=len, reverse=True) if node['ref'].startswith(name + ' ')), None)
            if name not in client.guard.names:
                continue
            citation = name + ' ' + ''.join(parsed[k] or '' for k in ('table', 'article', 'paragraph', 'item')) + (parsed['mok'] + '목' if parsed.get('mok') else '')
            citation += ' ' + ' '.join(v['raw'] for v in values(node['text'])[:12])
            client.guard.citations.add(citation)
            verified = client.call('verify_citations', citations=citation).get('verified') is True
        result.append(dict(law=node['ref'], ref=node['ref'], quote=cited['quote'], url=node.get('url', ''),
                           citation_verified=verified, quote_verified=True, sha256=node.get('sha256'), effective=node.get('effective')))
    return result


def evaluate(client, claim, nodes, period, rows, mock=False):
    nodes = effective_scope(nodes, period)
    fact = machine(claim, nodes)
    original = [claim['text']] + [n['text'] for n in nodes]
    def valid_date(value):
        try:
            return date.fromisoformat(value).isoformat() == value
        except (TypeError, ValueError):
            return False
    future = sorted({n.get('effective') for n in nodes if valid_date(n.get('effective'))})
    crossing = bool(period and period.get('from') and period.get('to') and any(period['from'] < eff <= period['to'] for eff in future))
    transitional = any('부칙' in n.get('ref', '') for n in nodes)
    verdict = dict(code='needs_check', basis=[], reason='근거 원문 확인이 필요합니다.', conditions=[], split=[], suggested_text=[])
    judged = 'interpretation'
    if fact['node_found'] and not transitional:
        if fact['decisive'] and not crossing:
            verdict.update(code=fact['decisive'], basis=[dict(ref=n['ref'], quote=n['text']) for n in nodes])
            judged = 'machine'
        else:
            payload = dict(claim=claim, sources=[{k: n.get(k) for k in ('ref', 'kind', 'effective', 'text')} for n in nodes],
                           machine={k: fact[k] for k in ('node_found', 'value_found', 'matched_values')}, notice_period=period)
            prompt = json.dumps(payload, ensure_ascii=False)
            sys = system('law_judge', mock)
            if sum(len(n['text']) for n in nodes) <= 12000 and len(json.dumps([sys, prompt], ensure_ascii=False).encode()) <= JUDGE_BYTES:
                try:
                    verdict = llm.complete_json('law_judge', sys, prompt, model='mock' if mock else service.active_model(), validate=validate_judge, retries=1, timeout=model_timeout(client))
                except llm.LLMError:
                    pass
            if fact.get('correction') and verdict['code'] == 'wrong':
                judged = 'machine'
    # Mechanical missing sources, dates and proved equality override the model.
    if not fact['node_found'] or transitional:
        verdict.update(code='needs_check', basis=[], split=[], suggested_text=[])
    elif crossing:
        verdict['code'] = 'split_by_date'
        allowed_dates = {period['from'], period['to']}
        for effective in future:
            try:
                allowed_dates.update((effective, (date.fromisoformat(effective) - timedelta(days=1)).isoformat()))
            except ValueError:
                continue
        verdict['split'] = [s for s in verdict['split'] if isinstance(s.get('quote'), str) and s['quote'] and
                            any(s['quote'] in n['text'] for n in nodes) and
                            not review_safety.inspect_text(s['quote'], verbatim=True)[1] and
                            all(s.get(k) is None or s[k] in allowed_dates for k in ('from', 'until'))]
        if not verdict['split']:
            verdict['split'] = [dict(**{'from': n.get('effective')}, until=None, code='needs_check', quote=n['text']) for n in nodes]
    elif fact['decisive'] == 'correct':
        verdict.update(code='correct', basis=[dict(ref=n['ref'], quote=n['text']) for n in nodes])
        judged = 'machine'
    if not crossing:
        verdict['split'] = []
    if period and period.get('action') in {'접수', '신청', '기타', None} and not crossing:
        verdict['code'] = 'needs_check'
    if fact.get('condition') and fact.get('value_found') and verdict['code'] == 'correct':
        verdict.update(code='conditional', reason='값 일치·적용 조건 확인 필요', suggested_text=[])
    basis = _verified_basis(client, verdict['basis'], nodes)
    strong = bool(basis) and all(b['citation_verified'] and b['quote_verified'] for b in basis) and len(basis) == len(verdict['basis'])
    if verdict['code'] == 'wrong' and not strong:
        verdict.update(code='needs_check', suggested_text=[])
    code = verdict['code']
    severity = 'staff' if code == 'needs_check' else 'fix' if code in {'conditional', 'split_by_date'} else None
    after_wrong = any(s.get('code') == 'wrong' and any(s.get('from') == n.get('effective') and
                      period['from'] < n.get('effective', '') <= period['to'] and s.get('quote') and s['quote'] in n['text'] for n in nodes)
                      for s in verdict['split']) if crossing else False
    if code == 'wrong' or (code == 'split_by_date' and strong and claim['affects_public'] and crossing and after_wrong and period.get('action') in {'처분', '납부'}):
        severity = 'block'
    generated = {}
    for field in ('reason',):
        generated[field] = safe_text(verdict[field], original) or review_safety.REMOVED
    for field in ('conditions', 'suggested_text'):
        generated[field] = [safe for raw in verdict[field] if (safe := safe_text(raw, original))]
    fixed = fix_adapter(rows, claim['text'], *(fact.get('correction') or ('', '')), judged) if code == 'wrong' else dict(op='none')
    candidates = [dict(op='none') for _ in generated['suggested_text']] if code == 'conditional' else []
    selected = [r for r in rows if claim['text'].replace('**', '').replace('__', '') in r['text'].replace('**', '').replace('__', '')]
    kinds = {v['kind'] for v in values(claim['text'])}
    kind = 'amount' if kinds & {'money', 'ratio', 'multiple'} else 'deadline' if kinds & {'days', 'months', 'hours'} else 'target' if re.search('대상|자격', claim['text']) else 'requirement'
    return dict(claim_id=claim['id'], kind=kind, verdict=code, label='값 일치·적용 조건 확인 필요' if fact.get('condition') and fact.get('value_found') else LABELS[code], severity=severity, code='B5' if severity == 'block' else None,
                spans=[dict(start=r['n'], end=r['n'], quote=r['text'], verified=True) for r in selected[:1]],
                notice_quote=claim['text'], law_quote=' / '.join(b['quote'] for b in basis), source_url=basis[0]['url'] if basis else '',
                basis=basis, condition=generated['conditions'], split=verdict['split'], judged_by=judged,
                problem=LABELS[code], reason=generated['reason'], suggested_text=generated['suggested_text'],
                fix=fixed, fix_status='law_basis' if fixed['op'] != 'none' else 'none', candidates=candidates,
                warning='시행일 전후 기준이 다릅니다. 적용 시점은 부칙과 처분일에 따라 다르니 소관 부서 확인 필요' if crossing else '')


def run(version, limits, client=None):
    enabled()
    mock = mcp_setup.mock_mode()
    numbered, counts, mapping = pii_mask.mask('\n'.join(r['n'] + '|' + r['text'] for r in version['lines']))
    rows = [dict(n=r.split('|', 1)[0], text=r.split('|', 1)[1]) for r in numbered.splitlines()]
    masked = '\n'.join(r['text'] for r in rows)
    client = client or law_mcp.Client(masked, replay=law_mcp_stub.Replay() if mock else None)
    ledger = budget.current()
    pins = verify_pin()
    result = dict(schema='pp.lawcheck/1', status='completed', checked_on=case.now()[:10], claims=[], law_sources=[],
                  paid_calls=0, model='mock' if mock else service.active_model(), mode='mock' if mock else 'real',
                  masked=counts, recipients=recipients.law_check(mock),
                  law_side_pin=dict(readme_sha256=pins['README.md'],
                                    cases_sha256={k: pins[k] for k in ('cases.json', 'cases-ordinance.json')},
                                    prompt_version={k: v for k, v in pins.items() if k.startswith('prompts/')}, files=pins), notice=NOTICE,
                  input_hash=case.digest(json.dumps([masked, verify_pin()], ensure_ascii=False)))
    try:
        run_progress.report('fetching')
        try:
            health = client.call('search_law_name', query='행정기본법')
            if not health.get('hits'):
                raise law_mcp.LookupFailed('law_health_failed')
        except law_mcp.LookupFailed:
            result.update(status='incomplete', error_code='law_mcp_unavailable')
            return result
        run_progress.report('extracting')
        try:
            extraction = llm.complete_json('law_extract', system('law_extract', mock), json.dumps(dict(notice=masked), ensure_ascii=False),
                                           model='mock' if mock else service.active_model(), validate=validate_extract, retries=1, timeout=model_timeout(client))
        except llm.LLMError:
            result.update(status='failed', error_code='law_extract_failed')
            return result
        failures = 0
        period, date_warning = resolve_period(extraction['notice_period'], masked, result['checked_on'])
        result.update(notice_period=period, date_warning=date_warning)
        for claim in extraction['claims']:
            plain = masked.replace('**', '').replace('__', '')
            if claim['text'].replace('**', '').replace('__', '') not in plain:
                continue
            if review_safety.inspect_text(claim['text'], verbatim=True)[1]:
                continue
            if not mock:
                # The extractor may not invent a law reference absent from the notice.
                claim['law_refs'] = [r for r in claim['law_refs'] if r['name'] in masked]
            sources, source_rows, changes, missing = [], [], [], False
            try:
                run_progress.report('fetching')
                sources, source_rows, changes, missing = fetch(client, claim, result['checked_on'])
                run_progress.report('judging')
                # Replay combines independent ordinance notices; its building dates do
                # not become application dates for the seven parking notices.
                claim_period = resolve_period(None, claim['text'], result['checked_on'])[0] if mock and claim['id'].startswith('busan-parking-') else period
                finding = evaluate(client, claim, sources, claim_period, rows, mock)
                finding['notice_period'] = claim_period
                if missing:
                    failures += 1
            except (law_mcp.LookupFailed, law_mcp.GuardBlocked):
                failures += 1
                finding = evaluate(client, claim, [], None, rows, mock)
            result['claims'].append(finding)
            for source in source_rows:
                source['fetched'] = [{k: n.get(k) for k in ('ref', 'url', 'sha256')} for n in sources]
                if source not in result['law_sources']:
                    result['law_sources'].append(source)
        if failures > len(extraction['claims']) / 2:
            result['status'] = 'incomplete'
    except budget.BudgetExceeded:
        result.update(status='incomplete', error_code='stopped_at_cap')
    except law_mcp.LookupFailed:
        result.update(status='incomplete', error_code='law_runtime_limit')
    finally:
        result.update(outbound=client.outbound, budget=ledger.snapshot(), paid_calls=len(ledger.entries),
                      counts=dict(checked=len(result['claims']), **{key: sum(c['verdict'] == key for c in result['claims']) for key in LABELS}),
                      severity_counts={key: sum(c['severity'] == key for c in result['claims']) for key in ('block', 'fix', 'staff')})
        run_progress.report('finalizing')
    result = json.loads(pii_mask.restore(json.dumps(result, ensure_ascii=False),
        {k: json.dumps(v, ensure_ascii=False)[1:-1] for k, v in mapping.items()}))
    return result


def policy(version, limits, reservation=None, credentials=None, public_check=None):
    enabled()
    confirmation = fixes.public_check(public_check)
    service.validate(version['text'], i_confirm_public=confirmation['i_confirm_public'])
    credentials = credentials or service.Credentials.from_env()
    mcp_setup.preflight(credentials, kind='law_check')
    with service._paid_run('law_check', dict(limits=limits, case_id=version['case_id']), reservation=reservation,
                           release_lock=reservation is None) as ledger:
        with mcp_setup.model_transport(credentials, service._api_transport, system_rules=''):
            result = run(version, limits)
    if getattr(ledger, 'settlement_warning', None):
        result['budget']['settlement_warning'] = ledger.settlement_warning
    return result
