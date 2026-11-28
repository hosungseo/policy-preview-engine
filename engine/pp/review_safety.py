"""Field-specific, always-on review checks shared with the optional response gate."""
from copy import deepcopy
import re

from . import numbers_copy, public_rules, safety_gate, segment

_TOKEN = re.compile(r'⟦[^⟧]+⟧|\d+(?:[,.：:/-]\d+)*(?:[%％])?|[가-힣A-Za-z]+')
_SENTENCES = re.compile(r'(?<=[.!?。！？])\s+')
REMOVED = '안전 검사로 설명 문장을 제외했습니다.'
RULE = 'review-fields/1'


def span_rows(rows, spans):
    positions = {row['n']: i for i, row in enumerate(rows)}
    selected = {}
    for span in spans:
        start, end = positions.get(span['start']), positions.get(span['end'])
        if start is None or end is None or start > end:
            return []
        for row in rows[start:end + 1]:
            selected[row['n']] = row
    return list(selected.values())


def _mask_words(text, originals):
    # Longest first; numeric boundaries prevent borrowing 0% from 90%.
    words = {m.group() for original in originals for m in _TOKEN.finditer(original)}
    for word in sorted(words, key=lambda s: (-len(s), s)):
        numeric = word[0].isdigit()
        left = r'(?<![\d,.])' if numeric else r'(?<![가-힣A-Za-z])'
        right = r'(?![\d,.])' if numeric else r'(?![가-힣A-Za-z])'
        text = re.sub(left + re.escape(word) + right, ' ', text)
    return text


def inspect_text(text, *, originals=(), verbatim=False, human_source=False):
    """Return retained sentences and (line, rule) hits; never borrow source injection."""
    retained, hits = [], []
    for lineno, line in enumerate(text.splitlines() or [text], 1):
        good = []
        for sentence in _SENTENCES.split(line):
            if not sentence:
                continue
            injection = safety_gate.scan_text(sentence, source=True)
            personal = not human_source and (public_rules.PERSON.search(sentence) or public_rules.ELECTION.search(sentence))
            rule = 'prompt_injection' if injection else 'review_output' if personal else None
            if rule is None and not verbatim and not human_source:
                rest = _mask_words(sentence, originals)
                if (public_rules.QUANTITY.search(rest) or public_rules.QUANTITY_ALIASES.search(rest)
                        or public_rules.REACTION_TAG.fullmatch(rest.strip()) or numbers_copy.violations(rest)):
                    rule = 'review_output'
                else:
                    other = safety_gate.scan_text(rest)
                    if other:
                        rule = other[0].rule
            if rule:
                hits.append((lineno, rule))
            else:
                good.append(sentence)
        retained.append(' '.join(good))
    return '\n'.join(retained).strip(), hits


def check_fields(finding, rows):
    data = deepcopy(finding)
    selected = span_rows(rows, data['spans'])
    originals = [row['text'] for row in selected]
    count = 0
    for span in data['spans']:
        cited = '\n'.join(row['text'] for row in span_rows(rows, [span]))
        if not segment.locate(span['quote'], cited):
            return None, 1
        _, hits = inspect_text(span['quote'], verbatim=True)
        if hits:
            return None, len(hits)
    for field in ('problem', 'reason'):
        text, hits = inspect_text(data[field], originals=originals)
        data[field] = text or REMOVED
        count += len(hits)
    fix = data['fix']
    by_id = {row['n']: row['text'] for row in rows}
    source = by_id.get(fix.get('line', fix.get('after')), '')
    if 'from_quote' in fix:
        quote = fix['from_quote']
        _, hits = inspect_text(quote, verbatim=bool(quote) and source.count(quote) == 1)
        if hits:
            data['fix'] = {'op': 'none'}
            return data, count + len(hits)
    fields = [fix[k] for k in ('to', 'text') if isinstance(fix.get(k), str)]
    fields += fix.get('parts', [])
    for text in fields:
        _, hits = inspect_text(text, originals=[source])
        if hits:
            data['fix'] = {'op': 'none'}
            count += len(hits)
            break
    return data, count


def contexts(data):
    """Schema paths, not a key called 'quote', identify EGM source and model fields."""
    result, roots = {}, []
    def path(base, key):
        return f'{base}.{key}' if base else key
    def walk(value, base=''):
        if isinstance(value, dict):
            schema = value.get('schema')
            if schema == 'pp.version/1':
                roots.append(base)
                if isinstance(value.get('text'), str):
                    result[path(base, 'text')] = dict(human_source=True)
                for i, row in enumerate(value.get('lines', [])):
                    result[path(base, f'lines[{i}].text')] = dict(human_source=True)
            elif schema == 'pp.review/1':
                roots.append(base)
                rows = _version_rows(value.get('version_id'))
                for i, finding in enumerate(value.get('findings', [])):
                    if not isinstance(finding, dict):
                        continue
                    prefix = path(base, f'findings[{i}]')
                    spans = finding.get('spans', [])
                    selected = span_rows(rows, spans) if rows else []
                    originals = [r['text'] for r in selected] or [s['quote'] for s in spans if s.get('verified')]
                    by_id = {r['n']: r['text'] for r in rows}
                    for j, span in enumerate(spans):
                        verified = bool(span.get('verified'))
                        result[path(prefix, f'spans[{j}].quote')] = dict(verbatim=verified)
                        if verified and span['start'] == span['end'] and span['start'] not in by_id:
                            by_id[span['start']] = span['quote']
                    for field in ('problem', 'reason'):
                        result[path(prefix, field)] = dict(originals=originals)
                    fix = finding.get('fix', {})
                    source = by_id.get(fix.get('line', fix.get('after')), '')
                    if isinstance(fix.get('from_quote'), str):
                        quote = fix['from_quote']
                        result[path(prefix, 'fix.from_quote')] = dict(verbatim=bool(quote) and source.count(quote) == 1)
                    for field in ('to', 'text'):
                        if isinstance(fix.get(field), str):
                            result[path(prefix, 'fix.' + field)] = dict(originals=[source])
                    for j, part in enumerate(fix.get('parts', [])):
                        result[path(prefix, f'fix.parts[{j}]')] = dict(originals=[source])
            elif schema == 'pp.lawcheck/1':
                roots.append(base)
                for i, claim in enumerate(value.get('claims', [])):
                    prefix = path(base, f'claims[{i}]')
                    originals = [claim.get('notice_quote', '')] + [b['quote'] for b in claim.get('basis', []) if b.get('quote_verified')]
                    for field in ('notice_quote', 'law_quote'):
                        result[path(prefix, field)] = dict(verbatim=True)
                    for field in ('problem', 'reason'):
                        result[path(prefix, field)] = dict(originals=originals)
                    for field in ('condition', 'suggested_text'):
                        for j, _ in enumerate(claim.get(field, [])):
                            result[path(prefix, f'{field}[{j}]')] = dict(originals=originals)
                    for j, basis in enumerate(claim.get('basis', [])):
                        result[path(prefix, f'basis[{j}].quote')] = dict(verbatim=bool(basis.get('quote_verified')))
                    for j, span in enumerate(claim.get('spans', [])):
                        result[path(prefix, f'spans[{j}].quote')] = dict(verbatim=bool(span.get('verified')))
                    for j, split in enumerate(claim.get('split', [])):
                        result[path(prefix, f'split[{j}].quote')] = dict(verbatim=split.get('quote') in originals)
                    fix = claim.get('fix', {})
                    for field in ('from_quote', 'to'):
                        if isinstance(fix.get(field), str):
                            result[path(prefix, 'fix.' + field)] = dict(originals=originals)
            for key, item in value.items():
                walk(item, path(base, key))
        elif isinstance(value, list):
            for i, item in enumerate(value):
                walk(item, f'{base}[{i}]')
    walk(data)
    return result, roots


def _version_rows(version_id):
    if not isinstance(version_id, str):
        return []
    from . import case, mcp_setup
    try:
        _, name = case.identity(version_id, 'v')
        value = case._read(case.folder(version_id) / (name + '.json'))
        return value['lines'] if value.get('id') == version_id and value.get('schema') == 'pp.version/1' else []
    except (mcp_setup.SetupError, OSError, ValueError, KeyError, TypeError):
        return []
