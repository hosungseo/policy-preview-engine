"""Replay the author's public sources; never invent a response to an unknown lookup."""
from copy import deepcopy
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1] / 'tests/fixtures/law_check'


def fixtures():
    return [json.loads((ROOT / name).read_text(encoding="utf-8")) for name in ('cases.json', 'cases-ordinance.json')]


def reference(text):
    return dict(article=(re.search(r'제(\d+(?:의\d+)?)조(?:의(\d+))?', text)[0]
                         if re.search(r'제(\d+(?:의\d+)?)조(?:의(\d+))?', text) else None),
                paragraph=(re.search(r'제\d+항', text)[0] if re.search(r'제\d+항', text) else None),
                item=(re.search(r'제\d+호', text)[0] if re.search(r'제\d+호', text) else None),
                table=(re.search(r'별표\s*\d+', text)[0] if re.search(r'별표\s*\d+', text) else None),
                mok=(re.search(r'([가-하])목', text)[1] if re.search(r'([가-하])목', text) else None))


def entries():
    national, ordinances = fixtures()
    rows = []
    for suite in (national, ordinances):
        for raw in suite['cases']:
            row = deepcopy(raw)
            basis = row.get('basis', [])
            if isinstance(basis, dict):
                basis = [basis]
            row['nodes'], row['refs'] = [], []
            for b in basis:
                ordinance = b.get('source') == 'ordinance'
                name = ordinances['ordinance']['name'] if ordinance else '주차장법' if b.get('source') == 'law' else national['law']['name']
                ref = dict(type='ordinance' if ordinance else 'law', name=name, **reference(b['article']))
                if ref not in row['refs']:
                    row['refs'].append(ref)
                row['nodes'].append(dict(ref=name + ' ' + b['article'], kind='ordinance' if ordinance else 'table_note' if '비고' in b['article'] else 'table_row' if '별표' in b['article'] else 'law',
                    effective='2026-04-08' if ordinance else '2025-10-01', text=b['quote'],
                    url=raw.get('source') or ordinances['ordinance' if ordinance else 'upper_law']['source']))
            if raw['expected'] == 'split_by_date':
                row['refs'] = [dict(type='law', name='건축법', article='제80조', paragraph='제2항', item=None, table=None)]
                row['nodes'] = [dict(ref='건축법 제80조제2항', kind='law', effective='2026-11-28' if i == 0 else s['from'],
                                     text=s['basis'].split("'")[1], url=raw['source']) for i, s in enumerate(raw['split'])]
            rows.append(row)
    return rows


def extract(prompt):
    text = json.loads(prompt)['notice']
    plain = text.replace('**', '').replace('__', '')
    sample = (ROOT / 'sample-input.md').read_text(encoding="utf-8").replace('**', '').replace('__', '')
    claims = []
    for ordinal, entry in enumerate(entries()):
        quote = entry['claim'] if entry['claim'] in plain else None
        if not quote and ordinal < 6 and '공무원 제안 규정' in plain:
            # Author's sample paraphrases its case sentences. Match the numbered source line.
            source = next((l for l in plain.splitlines() if l.startswith(f'{ordinal + 1}. ')), '')
            original = next((l for l in sample.splitlines() if l.startswith(f'{ordinal + 1}. ')), '')
            if source and source == original:
                quote = source
        if quote:
            claims.append(dict(id=entry['id'], text=quote, values=[], subject='', conditions=[],
                               law_refs=entry['refs'], affects_public=True))
    return dict(notice_period=dict(**{'from': '2027-01-01', 'to': '2027-03-31'}, action='기타') if '2027. 3. 31.' in text else None, claims=claims)


def judge(prompt):
    data = json.loads(prompt)
    row = next((e for e in entries() if e['id'] == data['claim']['id']), None)
    if not row:
        return dict(code='needs_check', basis=[], reason='근거 원문 확인 필요', conditions=[], split=[], suggested_text=[])
    return dict(code=row['expected'], basis=[dict(ref=n['ref'], quote=n['text']) for n in row['nodes']],
                reason='모의 근거 대조입니다.', conditions=[row['condition']] if row.get('condition') else [],
                split=[dict(**{'from': s.get('from'), 'until': s.get('until')}, code=s['verdict'], quote=row['nodes'][i]['text']) for i, s in enumerate(row.get('split', []))],
                suggested_text=[row['correct_value']] if row.get('correct_value') else [], judged_by='interpretation')


class Replay:
    def __init__(self):
        self.rows = entries()
        self.requests = []
        self.names = {'행정기본법': '1', '공무원 제안 규정': '277701',
                      '부산광역시 주차장 설치 및 관리 조례': '2120413', '주차장법': '1814', '건축법': '288701'}

    def request(self, tool, args):
        self.requests.append(dict(tool=tool, args=deepcopy(args)))
        if tool in {'search_law_name', 'search_ordinances'}:
            name = args['query']
            return dict(hits=[dict(name=name, mst=self.names[name], ef_yd='20251001', type='ordinance' if tool == 'search_ordinances' else 'law')] if name in self.names else [])
        name = next((name for name, serial in self.names.items() if serial == args.get('mst')), None)
        nodes = [n for r in self.rows for n in r['nodes'] if n['ref'].startswith((name or '\x00') + ' ')]
        if tool == 'verify_citations':
            assert '조례' not in args['citations'], 'ordinance must never enter national citation verification'
            return dict(verified=any(reference(args['citations']) == reference(n['ref']) and
                                    any(args['citations'].startswith(name + ' ') and n['ref'].startswith(name + ' ') for name in self.names)
                                    for row in self.rows for n in row['nodes'] if n['kind'] != 'ordinance'))
        if tool == 'get_upcoming_changes':
            return dict(upcoming=[dict(ef_yd='20270212', summary_ref='건축법 제80조제2항')] if name == '건축법' else [])
        if tool in {'get_article_list', 'compare_ordinance_with_law'}:
            return dict(nodes=nodes)
        if tool == 'get_attached_form':
            return dict(nodes=[n for n in nodes if f"별표 {args['no']}" in n['ref']])
        if tool == 'get_ordinance' and args.get('no') == '1':
            return dict(nodes=[dict(ref=name + ' 별표 1', kind='table_row', text='내용_없음', effective='2026-04-08', url='https://www.law.go.kr')])
        if tool in {'get_article', 'get_ordinance', 'get_law_as_of_date'}:
            found = [n for n in nodes if re.search(r'제' + re.escape(args['no']) + r'조(?:의\d+)?(?!\d)', n['ref'])]
            if tool == 'get_law_as_of_date':
                found = [n for n in found if n['effective'].replace('-', '') <= args['date']]
                if found:
                    effective = max(n['effective'] for n in found)
                    found = [n for n in found if n['effective'] == effective]
            return dict(nodes=found)
        return dict(nodes=[])
