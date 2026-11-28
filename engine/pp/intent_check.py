"""Free, versioned mechanical comparison of policy values, markers and line lineage."""
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher
import hashlib
import json
import re

from . import config, lines

RULE = "intent/2"
NOTICE = "값과 표지만 대조했습니다. 정책 내용이 같다는 보증은 아닙니다."
CATEGORIES = ('date', 'time', 'range', 'period', 'money', 'ratio', 'age', 'quantity',
              'target', 'condition', 'negation', 'obligation', 'reference', 'location')
MARKERS = frozenset({'condition', 'negation', 'obligation', 'reference'})
_DATE = re.compile(r'(?<!\d)(?:(\d{4})[.년/-]\s*)?(\d{1,2})[.월/-]\s*(\d{1,2})(?:[.일])?(?:\s*\(([월화수목금토일])(?:요일)?\))?(?!\d)')
_TIME = re.compile(r'(?<!\d)(오전|오후)?\s*(\d{1,2})(?::(\d{2})|시(?!간)(?:\s*(\d{1,2})분)?)(?!\d)')
_NEGATION = re.compile(r'않|없|아니|못|안(?=\s*(?:됩니다|된다|돼|되면))|불가능|불가|불허|불인정|불승인|불포함|불이익|미제출|미납|미충족')
_OBLIGATION = re.compile(r'하여야|해야|반드시|필수|금지|할\s*수\s*없|제한|탈락|취소|제출|납부|신고')
_REFERENCE = re.compile(r'해당|위의|(?<![가-힣])위(?![가-힣])|상기|이\s*경우|같은|전항|(?<![가-힣])동(?=\s*[^\s]*(?:법|령|규칙|규정|조례))')
_CONDITION = re.compile(r'다만|(?<![가-힣])단(?=\s*[,，])|제외|예외|경우에\s*한하여|에\s*한함|원칙적으로|우선|이상|이하|초과|미만|이내')
_TARGET = re.compile(r'수급자|차상위|장애인|한부모|거주자|세대주|본인|소유자|등록|체납|외국인')
_OPEN = re.compile(r'(?<![가-힣])(?:등|외)(?![가-힣])|포함')
_INSTITUTION_EXCLUDED = frozenset('신청 요청 청구 청약 효과 결과 과정 과태료 과목 성과 팀장'.split())
_CITY_EXCLUDED = frozenset('신청시 접수시 이용시 방문시 필요시 해당시 제출시 변경시'.split())
_HEADING_WORDS = frozenset('기간 방법 장소 접수 시간 서류 대상 예외 문의처'.split())
_PERMISSION = re.compile(r'가능|불가|필수|제한|무료|의무|금지')


def values(text, *, year=None):
    result = {key: [] for key in CATEGORIES}
    occupied = []
    def add(category, pattern, convert, *, source=None, consume=False):
        for match in re.finditer(pattern, text if source is None else source):
            value = convert(match)
            if value is not None:
                result[category].append(value)
                if consume:
                    occupied.append(match.span())
    def date_value(match):
        explicit, month, day, weekday = match.groups()
        inherited = int(explicit) if explicit else year
        month, day = int(month), int(day)
        try:
            parsed = date(inherited or 2000, month, day)
        except ValueError:
            return 'invalid:' + match.group()
        value = f'{inherited or ""}-{month:02d}-{day:02d}'
        if inherited and weekday and weekday != '월화수목금토일'[parsed.weekday()]:
            value += ':weekday_mismatch:' + weekday
        return value
    add('date', _DATE, date_value, consume=True)
    def time_value(match):
        ampm, hour, minute, korean_minute = match.groups()
        hour, minute = int(hour), int(minute or korean_minute or 0)
        if ampm:
            hour = hour % 12 + (12 if ampm == '오후' else 0)
        return f'{hour:02d}:{minute:02d}' if hour < 24 and minute < 60 else 'invalid:' + match.group()
    add('time', _TIME, time_value, consume=True)
    for pattern, convert, category in ((_DATE, date_value, 'date'), (_TIME, time_value, 'time')):
        endpoints = list(pattern.finditer(text))
        for left, right in zip(endpoints, endpoints[1:]):
            between = text[left.end():right.start()].strip()
            if between in {'~', '～', '부터'}:
                suffix = text[right.end():].lstrip()
                end = 'exclusive' if suffix.startswith(('미만', '초과')) else 'within' if suffix.startswith('이내') else 'inclusive'
                result['range'].append(f'{category}:{convert(left)}:{convert(right)}:{end}')
    def money(match):
        total = Decimal(0)
        for amount, units in re.findall(r'(\d[\d,]*(?:\.\d+)?)\s*([천만억]*)', match['amount']):
            scale = 1
            for unit in units:
                scale *= {'천': 1000, '만': 10000, '억': 100000000}[unit]
            total += Decimal(amount.replace(',', '')) * scale
        prefix = (match['cycle'] or '').strip()
        prefix = {'매월': '월', '매년': '연', '매일': '일'}.get(prefix, prefix)
        return (prefix + ':' if prefix else '') + format(total.normalize(), 'f')
    add('money', r'(?P<cycle>매월|매년|매일|월|연|일)?\s*(?P<amount>(?:\d[\d,]*(?:\.\d+)?\s*[천만억]*\s*)+)원', money, consume=True)
    add('ratio', r'(\d+(?:\.\d+)?)\s*(%|％|퍼센트|할)',
        lambda m: format((Decimal(m[1]) / (10 if m[2] == '할' else 100)).normalize(), 'f'), consume=True)
    add('age', r'(만\s*)?(\d+)(?:\s*[~～]\s*(\d+))?\s*세(?!대)(?:\s*(이상|이하|초과|미만|넘은))?',
        lambda m: f'{m[2]}:{m[3] or m[2]}:{m[4] or "="}:{bool(m[1])}', consume=True)
    # Mask dates/times/amounts/ages before durations, so dates do not become N년/N일.
    remainder = list(text)
    for start, end in occupied:
        remainder[start:end] = ' ' * (end - start)
    rest = ''.join(remainder)
    range_spans = []
    for match in re.finditer(r'(\d+)\s*(일|개월|년|주|시간|시|명|대|개|건)?\s*(?:[~～]|부터)\s*(\d+)\s*(일|개월|년|주|시간|시|명|대|개|건)(까지|이내)?', rest):
        result['range'].append(f'{match[1]}:{match[3]}:{match[4]}:{"within" if match[5] == "이내" else "inclusive"}')
        range_spans.append(match.span())
    for start, end in range_spans:
        remainder[start:end] = ' ' * (end - start)
    rest = ''.join(remainder)
    add('period', r'(매월|매년|매일)?\s*(\d+)\s*(개월|시간|년|주|일)',
        lambda m: f'{m[1] or ""}:{m[2]}:{m[3]}', source=rest)
    if '반년' in rest:
        result['period'] += ['반년'] * rest.count('반년')
    add('quantity', r'(\d+)\s*(세대|대|명|회|건|개)(?!월)', lambda m: m[1] + m[2], source=rest)
    # Spelled counts stay spelled; the design deliberately does not equate 한 대 and 1대.
    add('quantity', r'(?<![가-힣])((?:한|두|세|네)\s*(?:대|명|회|건|개|세대))', lambda m: m[1], source=rest)
    result['target'] += [m.group() for m in _TARGET.finditer(text)]
    result['target'] += [m.group() for m in _OPEN.finditer(text)]
    for match in _TARGET.finditer(text):
        attached = re.match(r'(등|외)(?=$|[\s,·.은는이가을를])', text[match.end():])
        if attached:
            result['target'].append(attached[1])
    for token in re.findall(r'[가-힣]+', text):
        province = config.to_raw_province(token)
        if province:
            result['target'].append(province)
    for key, pattern in (('condition', _CONDITION), ('negation', _NEGATION), ('obligation', _OBLIGATION), ('reference', _REFERENCE)):
        result[key] = [re.sub(r'\s+', '', m.group()) for m in pattern.finditer(text)]
    locations = []
    for pattern, excluded in ((r'[가-힣]{2,}(?:센터|공사|청|과|팀)(?![가-힣])', _INSTITUTION_EXCLUDED),
                              (r'[가-힣]{2,}(?:시|군|구)(?![가-힣])', _CITY_EXCLUDED)):
        locations.extend(m.group() for m in re.finditer(pattern, text)
                         if m.group() not in excluded and not config.to_raw_province(m.group()))
    contact = (r'(?:https?://|www\.)[^\s,]+|(?<![@\w])(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,63}(?:/[^\s,]*)?|'
               r'0\d{1,2}-\d{3,4}-\d{4}|1[568]\d{2}-\d{4}|[가-힣]+(?:로|길)\s*\d+(?:-\d+)?')
    locations.extend(m.group().rstrip('.') for m in re.finditer(contact, text))
    result['location'] = sorted(locations)
    return {key: sorted(value) for key, value in result.items()}


def policy_values(text):
    return {key: value for key, value in values(text).items() if key not in {'negation', 'obligation', 'reference'}}


def split_norm(text):
    text = re.sub(r'하(?:고|며|여)\s*,', '합니다.', text)
    text = re.sub(r'이고\s*,', '입니다.', text)
    return re.sub(r'\s+', '', lines.norm(text))


def split_matches(original, parts):
    return 2 <= len(parts) <= 3 and split_norm(original) == split_norm(''.join(parts))


def heading_status(text, following):
    if not lines.allowed_new_heading(text, following):
        return 'policy_change'
    content = re.sub(r'^(?:[□■◆◇▣○●◦①-⑳]|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.|[가나다라마바사아자차카타파하][.)]\s+|\d{1,2}\.\s+|\(\d+\))\s*', '', text)
    words = re.findall(r'[^\W\d_]+', content)
    if any(word not in following and word not in _HEADING_WORDS for word in words):
        return 'needs_staff'
    if any(m.group() not in following for m in _PERMISSION.finditer(text)):
        return 'needs_staff'
    return 'ready'


def align_groups(base, target):
    """Each original line owns one target group; moved duplicates use their neighbours."""
    pairs, kinds, remaining = {}, {}, set(range(len(target)))
    def neighbour_score(i, j):
        return sum(0 <= i + d < len(base) and 0 <= j + d < len(target)
                   and lines.norm(base[i + d]['text']) == lines.norm(target[j + d]['text']) for d in (-1, 1))
    for i, row in enumerate(base):
        exact = [j for j in remaining if lines.norm(row['text']) == lines.norm(target[j]['text'])]
        if exact:
            j = max(exact, key=lambda j: (neighbour_score(i, j), -abs(i - j), -j))
            pairs[i], kinds[i] = [j], 'same'
            remaining.remove(j)
    for i, row in enumerate(base):
        if i in pairs:
            continue
        candidates = []
        for j in sorted(remaining):
            for width in (2, 3):
                group = list(range(j, j + width))
                if all(k in remaining for k in group) and split_matches(row['text'], [target[k]['text'] for k in group]):
                    candidates.append(group)
        if candidates:
            group = min(candidates, key=lambda group: abs(i - group[0]))
            pairs[i], kinds[i] = group, 'split'
            remaining.difference_update(group)
    for i, row in enumerate(base):
        if i in pairs or not remaining:
            continue
        ranked = [(SequenceMatcher(None, lines.norm(row['text']), lines.norm(target[j]['text'])).ratio(), -abs(i - j), -j) for j in remaining]
        score, _, negative_j = max(ranked)
        if score >= .6:
            j = -negative_j
            pairs[i], kinds[i] = [j], 'changed'
            remaining.remove(j)
    return pairs, kinds, sorted(remaining)


def align(base, target):
    pairs, _, new = align_groups(base, target)
    return {i: group[0] for i, group in pairs.items()}, new


def allowed_releases(item, source):
    if item['severity'] != 'block' or item['item_kind'] in {'unaligned', 'too_large'}:
        return []
    allowed = ['dept_confirmed']
    if (item['item_kind'] not in {'line_missing', 'new_sentence', 'unreadable_line'}
            and source.startswith(('fix:', 'edited')) and item['new_value_in_original']):
        allowed.insert(0, 'intended')
    return allowed


def _years(base):
    first = next((int(m[1]) for row in base for m in _DATE.finditer(row['text']) if m[1]), None)
    current, years = first, {}
    for i, row in enumerate(base):
        explicit = next((int(m[1]) for m in _DATE.finditer(row['text']) if m[1]), None)
        current = explicit or current
        years[i] = current
    return years


def compare(original, revised, *, source='edited'):
    base, target = lines.split(original), lines.split(revised)
    pairs, kinds, new = align_groups(base, target)
    alignment = dict(same=0, changed=0, split=0, missing=0, duplicated=0, new_heading=0, new_sentence=0)
    items, totals = [], {key: [0, 0] for key in CATEGORIES}
    years = _years(base)
    original_values = {key: [] for key in CATEGORIES}
    for i, row in enumerate(base):
        for key, value in values(row['text'], year=years[i]).items():
            original_values[key] += value
            totals[key][0] += len(value)

    def item(kind, category, old_line, old, new_line, value, anchor='', severity='block', year=None):
        in_original = (bool(value) and all(v in original_values.get(category, []) for v in value)) if isinstance(value, list) else (
            isinstance(value, str) and any(lines.norm(value) == lines.norm(r['text']) for r in base))
        if kind == 'new_sentence':
            extracted = [(key, v) for key, group in values(value, year=year).items() for v in group if key not in MARKERS]
            in_original = bool(extracted) and all(v in original_values[key] for key, v in extracted)
        key = [RULE, kind, category, old_line or 'new' + anchor, old, value]
        entry = dict(item_id='ti_' + hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:10],
                     item_kind=kind, severity=severity, code='B4' if severity == 'block' else None, category=category, source=source,
                     base=dict(line=old_line, value=old), target=dict(line=new_line, value=value),
                     new_value_in_original=in_original, release=None)
        entry['allowed_release'] = allowed_releases(entry, source)
        items.append(entry)

    for i, row in enumerate(base):
        if i not in pairs:
            alignment['missing'] += 1
            item('line_missing', 'line', row['n'], row['text'], None, None)
            continue
        group = pairs[i]
        other = target[group[0]]
        combined = ' '.join(target[j]['text'] for j in group)
        alignment[kinds[i]] += 1
        old_values, new_values = values(row['text'], year=years[i]), values(combined, year=years[i])
        invalid_value = any(v.startswith('invalid:') for group in new_values.values() for v in group)
        if (invalid_value or '�' in combined or ('|' in combined and combined.count('|') == 1)
                or any(ord(c) < 32 and c != '\t' for c in combined)):
            item('unreadable_line', 'line', row['n'], row['text'], other['n'], combined)
        for category, old in old_values.items():
            value = new_values[category]
            totals[category][1] += len(value)
            changed = len(old) != len(value) if category in {'negation', 'obligation', 'reference'} else old != value
            if changed:
                kind = 'marker_changed' if category in MARKERS else 'value_changed' if old and value else 'value_added' if value else 'value_missing'
                item(kind, category, row['n'], old, other['n'], value)
    for j in new:
        row = target[j]
        previous = [(i, k) for i, group in pairs.items() for k in group if k < j]
        anchor = max(previous, key=lambda p: p[1])[0] if previous else -1
        following_line = target[j + 1]['text'] if j + 1 < len(target) else ''
        if lines.allowed_new_heading(row['text'], following_line):
            alignment['new_heading'] += 1
            following = '\n'.join(r['text'] for r in target[j + 1:])
            if heading_status(row['text'], following) == 'needs_staff':
                item('heading_new_word', 'heading', None, None, row['n'], row['text'], f'@{anchor}#{j}', severity='fix')
        elif any(lines.norm(row['text']) == lines.norm(b['text']) for b in base):
            alignment['duplicated'] += 1
            item('line_duplicated', 'line', None, None, row['n'], row['text'], f'@{anchor}#{j}')
        else:
            alignment['new_sentence'] += 1
            anchor_end = max(pairs.get(anchor, [-1]))
            occurrence = sum(anchor_end < k <= j for k in new)
            label = base[anchor]['n'] if anchor >= 0 else 'start'
            item('new_sentence', 'line', None, None, row['n'], lines.norm(row['text']), f'@{label}#{occurrence}', year=years.get(anchor))
    owner = {j: i for i, group in pairs.items() for j in group}
    for i in range(1, len(base)):
        if i not in pairs or i - 1 not in pairs:
            continue
        dependent = (not re.search(r'(?:다\.|요\.|[.!?])$', base[i - 1]['text'])
                     or re.match(r'^(?:다만|단\s*[,，]|이 경우|위|해당)', base[i]['text']))
        if not dependent:
            continue
        start = min(pairs[i])
        previous = max((j for j in owner if j < start and owner[j] != i), default=None)
        intervening = range(max(pairs[i - 1]) + 1, start) if start > max(pairs[i - 1]) else ()
        new_heading = any(j in new and lines.allowed_new_heading(target[j]['text'], target[j + 1]['text'] if j + 1 < len(target) else '') for j in intervening)
        if previous is None or owner[previous] != i - 1 or new_heading:
            marker = values(base[i]['text'])['condition'] or [lines.norm(base[i]['text'])]
            item('condition_detached', 'condition', base[i]['n'], marker, target[start]['n'], marker)
    if base and len(pairs) / len(base) < .6:
        item('too_large', 'line', None, None, None, None)
    return dict(schema='pp.intent/1', rule_version=RULE, alignment=alignment,
                categories={k: dict(base_n=a, target_n=b, result='same' if a == b and not any(i['category'] == k for i in items) else 'changed') for k, (a, b) in totals.items()},
                items=items, open_blocks=sum(i['severity'] == 'block' for i in items), released_blocks=0, notice=NOTICE)
