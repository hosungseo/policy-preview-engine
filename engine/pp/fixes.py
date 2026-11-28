"""Free fix application, replay, source lineage and audited intent releases."""
from copy import deepcopy
import re
from uuid import uuid4

from . import case, intent_check, lines, mcp_setup, service


def public_check(value):
    keys = {"text_status", "no_unannounced_decision", "no_personal_data", "i_confirm_public"}
    if (not isinstance(value, dict) or value.keys() - keys or value.get("text_status") not in {"published", "fictional"}
            or value.get("no_unannounced_decision") is not True or value.get("no_personal_data") is not True
            or type(value.get("i_confirm_public", False)) is not bool):
        raise mcp_setup.SetupError("public_check_required")
    return {**value, "i_confirm_public": value.get("i_confirm_public", False)}


def _source(record, version, item):
    """Follow a target line to the most recent recorded human or machine change."""
    current, line = version, item['target']['line']
    while current['parent_id']:
        parent = record.artifact(current['parent_id'], 'v')
        pairs, kinds, _ = intent_check.align_groups(parent['lines'], current['lines'])
        position = next((j for j, row in enumerate(current['lines']) if row['n'] == line), None)
        origin = next((i for i, group in pairs.items() if position in group), None)
        category = item['category']
        if origin is not None and category in intent_check.CATEGORIES and item['item_kind'].startswith(('value_', 'marker_')):
            year = intent_check._years(parent['lines'])[origin]
            before = intent_check.values(parent['lines'][origin]['text'], year=year)[category]
            after = intent_check.values(' '.join(current['lines'][j]['text'] for j in pairs[origin]), year=year)[category]
            equal = len(before) == len(after) if category in {'negation', 'obligation', 'reference'} else before == after
            if equal:
                line, current = parent['lines'][origin]['n'], parent
                continue
        for change in reversed(current['changes']):
            if line in change['to_lines'] and change['status'] in {'applied', 'anchor_edited', 'already_applied'}:
                return change['source']
        for edit in current['edited_lines']:
            if line == edit.get('new_line') and edit.get('kind') != 'same':
                return 'edited'
        if line is None:
            return 'unknown'
        if origin is None or kinds[origin] == 'changed':
            return 'unknown'
        line, current = parent['lines'][origin]['n'], parent
    return 'unknown'


def add_intent(record, version, releases=None):
    original = record.artifact(record.data['versions'][0]['id'], 'v')
    result = intent_check.compare(original['text'], version['text'], source='unknown')
    lineage, current = [], version['id']
    while current:
        lineage.append(current)
        current = record.artifact(current, 'v')['parent_id']
    previous = []
    for ancestor in lineage:
        latest = record.latest_intent(ancestor)
        if latest:
            previous.extend(record.artifact(latest['id'], 'int')['items'])
    for item in result['items']:
        item['source'] = _source(record, version, item)
        item['allowed_release'] = intent_check.allowed_releases(item, item['source'])
        old = next((old for old in previous if old['item_id'] == item['item_id'] and old.get('release')
                    and old['release']['kind'] in item['allowed_release']), None)
        if old:
            item['release'] = deepcopy(old['release'])
            if old['release']['version_id'] != version['id']:
                item['release']['carried_from'] = old['release'].get('carried_from', old['release']['version_id'])
    by_id = {i['item_id']: i for i in result['items']}
    pending, seen = [], set()
    for release in releases or []:
        if not isinstance(release, dict) or release.keys() - {'item_id', 'kind', 'reason'}:
            raise mcp_setup.SetupError('release_rejected')
        item = by_id.get(release.get('item_id'))
        reason = release.get('reason')
        if (not item or release.get('item_id') in seen or release.get('kind') not in item['allowed_release']
                or not isinstance(reason, str) or not 5 <= len(reason.strip()) <= 300
                or service.public_rules.PERSON.search(reason) or service.public_rules.ELECTION.search(reason)):
            raise mcp_setup.SetupError('release_rejected')
        seen.add(item['item_id'])
        entry = dict(release, reason=reason.strip(), at=case.now(), version_id=version['id'])
        item['release'] = entry
        pending.append(entry)
    result.update(id=f"{record.data['id']}.int{len(record.data['intents']) + 1}", case_id=record.data['id'],
                  base_version=original['id'], target_version=version['id'], mode=record.data['mode'],
                  open_blocks=sum(i['severity'] == 'block' and not i['release'] for i in result['items']),
                  released_blocks=sum(bool(i['release']) for i in result['items']))
    record.put(result)
    record.data['intents'].append(dict(id=result['id'], version_id=version['id'], open_blocks=result['open_blocks'], released_blocks=result['released_blocks']))
    if pending:
        import json
        import os
        fd = os.open(record.directory / 'releases.jsonl', os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, 'a', encoding='utf-8') as stream:
            for entry in pending:
                stream.write(json.dumps(entry, ensure_ascii=False) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
    return result


def check_intent(from_id, release=None):
    case.identity(from_id, "v")
    with case.locked(from_id) as record:
        case.check_mode(record)
        return add_intent(record, record.artifact(from_id, "v"), release)


_CHANGE_REASON = {
    'anchor_edited': '직접 고친 줄에 인용 조각을 다시 붙였습니다. 담당자가 확인하세요.',
    'already_applied': '같은 고침이 이미 있어 다시 넣지 않았습니다.',
    'stale': '검토받은 줄이나 인용 조각이 바뀌어 적용하지 않았습니다.',
    'conflict': '앞 고칠 문구가 같은 줄을 건드려 적용하지 않았습니다.',
    'skipped_policy_change': '정책 내용을 바꾸는 제안이라 적용하지 않았습니다.',
    'skipped_invalid': '적용 조건이 맞지 않아 적용하지 않았습니다.',
    'skipped_none': '고칠 문구가 없습니다.',
    'skipped_candidate': '후보를 골라야 하므로 자동 적용하지 않았습니다.',
}


def apply_fixes(review_id, accept=None, reject=None, edited_text=None, redo_from=None, public_check_value=None):
    from . import review_lenses
    ids = [review_id] if isinstance(review_id, str) else review_id
    if not isinstance(ids, list) or not ids or len(set(ids)) != len(ids):
        raise mcp_setup.SetupError('wrong_id_kind')
    for value in ids:
        _, name = case.identity(value)
        if not name or not name.startswith(('rev', 'law')):
            raise mcp_setup.SetupError('wrong_id_kind')
    if redo_from is not None and edited_text is not None:
        raise mcp_setup.SetupError('input_rejected')
    if public_check_value is not None and edited_text is None:
        raise mcp_setup.SetupError('input_rejected')
    accept, reject = ([] if accept is None else accept), ([] if reject is None else reject)
    if (accept != 'ready_all' and (not isinstance(accept, list) or any(type(n) not in {str, int} for n in accept))) or not isinstance(reject, list):
        raise mcp_setup.SetupError('input_rejected')
    with case.locked(ids[0]) as record:
        case.check_mode(record)
        reviews = [record.artifact(value) for value in ids]
        version_id = reviews[0]['version_id']
        if any(review['version_id'] != version_id for review in reviews):
            raise mcp_setup.SetupError('input_rejected')
        base = record.artifact(version_id, 'v')
        confirmation = None
        if redo_from:
            previous = record.artifact(redo_from, 'v')
            batch = previous.get('batch') or {}
            if batch.get('base_version_id') != version_id or batch.get('sources') != ids:
                raise mcp_setup.SetupError('input_rejected')
            edited_text = batch['edited_input']
            if edited_text is not None:
                confirmation = record.confirmations(redo_from)
        elif edited_text is not None:
            confirmation = public_check(public_check_value)
        if edited_text is not None:
            service.validate(edited_text, i_confirm_public=confirmation['i_confirm_public'])
        findings = {str(f['number']): (review['id'], f) for review in reviews
                    for f in review['claims' if review['schema'] == 'pp.lawcheck/1' else 'findings']}
        rejected_numbers = {str(d['number']) for d in record.data['decisions'] if d['source_id'] in ids and d['action'] == 'reject'}
        if accept == 'ready_all':
            selected = [f['number'] for _, f in findings.values() if f['fix_status'] == 'ready' and not f.get('candidates') and str(f['number']) not in rejected_numbers]
        else:
            selected = list(dict.fromkeys(accept))
        choices = {}
        for selector in selected:
            key, candidate = str(selector), None
            if key not in findings:
                match = re.fullmatch(r'(.+)([a-z])', key)
                if not match or match[1] not in findings:
                    raise mcp_setup.SetupError('decision_rejected')
                key, candidate = match[1], ord(match[2]) - ord('a')
            finding = deepcopy(findings[key][1])
            candidates = finding.get('candidates') or []
            if candidates:
                if candidate is None or candidate >= len(candidates):
                    raise mcp_setup.SetupError('input_rejected')
                finding['fix'] = deepcopy(candidates[candidate])
                finding['fix_status'] = review_lenses.fix_status(finding['fix'], base['lines'])
            elif candidate is not None:
                raise mcp_setup.SetupError('input_rejected')
            choices[selector] = (findings[key][0], finding)
        for rejection in reject:
            if (not isinstance(rejection, dict) or rejection.keys() - {'number', 'reason', 'dept_confirmed'}
                    or str(rejection.get('number')) not in findings or not isinstance(rejection.get('reason'), str)
                    or not 5 <= len(rejection['reason'].strip()) <= 300
                    or service.public_rules.PERSON.search(rejection['reason']) or service.public_rules.ELECTION.search(rejection['reason'])):
                raise mcp_setup.SetupError('decision_rejected')
            source_id, finding = findings[str(rejection['number'])]
            if finding.get('code') == 'B5' and rejection.get('dept_confirmed') is not True:
                raise mcp_setup.SetupError('decision_rejected')
        if {str(f['number']) for _, f in choices.values()} & {str(r['number']) for r in reject}:
            raise mcp_setup.SetupError('input_rejected')
        if len({str(f['number']) for _, f in choices.values()}) != len(choices):
            raise mcp_setup.SetupError('input_rejected')
        if not selected and edited_text is None and not reject:
            raise mcp_setup.SetupError('input_rejected')
        if (selected or edited_text is not None) and len(record.data['versions']) >= 10:
            raise mcp_setup.SetupError('version_limit')
        rows = deepcopy(lines.split(edited_text) if edited_text is not None else base['lines'])
        pairs, pair_kinds, new = intent_check.align_groups(base['lines'], rows)
        groups = {base['lines'][i]['n']: [rows[j] for j in group] for i, group in pairs.items()}
        anchors = {key: value[0] for key, value in groups.items() if len(value) == 1}
        human_changes = []
        if edited_text is not None:
            for i, group in pairs.items():
                if pair_kinds[i] != 'same':
                    for j in group:
                        human_changes.append((base['lines'][i]['n'], rows[j], pair_kinds[i]))
            human_changes.extend((None, rows[j], 'new') for j in new)
            human_changes.extend((row['n'], None, 'missing') for i, row in enumerate(base['lines']) if i not in pairs)
        touched, changes = set(), []
        base_positions = {row['n']: i for i, row in enumerate(base['lines'])}
        def order(selector):
            finding = choices[selector][1]
            number = str(finding['number'])
            numeric = re.search(r'\d+', number)
            return (base_positions.get((finding.get('spans') or [{}])[0].get('start'), len(base_positions)),
                    int(numeric.group()) if numeric else 0, number.startswith('법'), str(selector))
        selected.sort(key=order)
        for number in selected:
            source_id, finding = choices[number]
            if not finding.get('spans'):
                raise mcp_setup.SetupError('decision_rejected')
            fix, status = finding['fix'], finding['fix_status']
            affected, to_rows = [], []
            if status not in {'ready', 'needs_staff', 'law_basis'}:
                status = 'skipped_' + (status if status in {'policy_change', 'invalid', 'none'} else 'invalid')
            elif fix['op'] == 'replace':
                affected = [fix['line']]
                row = anchors.get(fix['line'])
                if touched.intersection(affected):
                    status = 'conflict'
                elif row is None:
                    status = 'stale'
                elif fix['from_quote'] and row['text'].count(fix['from_quote']) == 1:
                    original = base['lines'][base_positions[fix['line']]]['text']
                    status = 'applied' if lines.norm(row['text']) == lines.norm(original) else 'anchor_edited'
                    replacement = row['text'].replace(fix['from_quote'], fix['to'], 1)
                    if len(lines.split(replacement)) != 1:
                        status = 'skipped_invalid'
                    else:
                        row['text'] = replacement
                        to_rows = [row]
                else:
                    status = 'already_applied' if fix['to'] and fix['to'] in row['text'] else 'stale'
                    if status == 'already_applied':
                        to_rows = [row]
            elif fix['op'] == 'move':
                start, end = base_positions.get(fix['from'], -1), base_positions.get(fix['to'], -1)
                affected = [r['n'] for r in base['lines'][start:end + 1]] if 0 <= start <= end else []
                moving = [anchors.get(n) for n in affected]
                after = anchors.get(fix['after'])
                positions = [next((i for i, row in enumerate(rows) if row is r), -1) for r in moving]
                if touched.intersection(affected):
                    status = 'conflict'
                elif not moving or any(r is None for r in moving) or after is None or after in moving or positions != list(range(positions[0], positions[0] + len(moving))):
                    status = 'stale'
                else:
                    after_index = next(i for i, r in enumerate(rows) if r is after)
                    status = 'already_applied' if positions[0] == after_index + 1 else 'applied'
                    if status == 'applied':
                        rows = [r for r in rows if not any(r is m for m in moving)]
                        index = next(i for i, r in enumerate(rows) if r is after) + 1
                        rows[index:index] = moving
                    to_rows = moving
            elif fix['op'] == 'insert':
                affected = [fix['after']]
                after = anchors.get(fix['after'])
                if touched.intersection(affected):
                    status = 'conflict'
                elif after is None:
                    status = 'stale'
                else:
                    index = next(i for i, r in enumerate(rows) if r is after) + 1
                    if index < len(rows) and lines.norm(rows[index]['text']) == lines.norm(fix['text']):
                        status, to_rows = 'already_applied', [rows[index]]
                    else:
                        inserted = dict(text=fix['text'], blank_after=0)
                        rows.insert(index, inserted)
                        status, to_rows = 'applied', [inserted]
            elif fix['op'] == 'split':
                affected = [fix['line']]
                group = groups.get(fix['line'], [])
                original = base['lines'][base_positions[fix['line']]]['text']
                if touched.intersection(affected):
                    status = 'conflict'
                elif len(group) > 1 and intent_check.split_matches(original, [r['text'] for r in group]):
                    status, to_rows = 'already_applied', group
                elif len(group) != 1 or lines.norm(group[0]['text']) != lines.norm(original):
                    status = 'stale'
                else:
                    index = next(i for i, r in enumerate(rows) if r is group[0])
                    to_rows = [dict(text=part, blank_after=0) for part in fix['parts']]
                    to_rows[-1]['blank_after'] = group[0].get('blank_after', 0)
                    rows[index:index + 1] = to_rows
                    status = 'applied'
            else:
                status = 'skipped_invalid'
            if status in {'applied', 'anchor_edited'}:
                touched.update(affected)
            changes.append(dict(source=('law:' if source_id.split('.')[-1].startswith('law') else 'fix:') + str(number),
                                op=fix['op'], status=status, reason=_CHANGE_REASON.get(status, ''),
                                from_lines=affected, to_lines=[], _rows=to_rows))
        if accept == 'ready_all':
            for _, finding in findings.values():
                if finding.get('candidates'):
                    changes.append(dict(source='fix:' + str(finding['number']), op=finding['fix']['op'], status='skipped_candidate',
                                        reason=_CHANGE_REASON['skipped_candidate'], from_lines=[], to_lines=[], _rows=[]))
        def row_numbers(target_rows):
            return [f'L{i + 1:03d}' for i, row in enumerate(rows) if any(row is r for r in target_rows)]
        for change in changes:
            change['to_lines'] = row_numbers(change.pop('_rows'))
        version = None
        if selected or edited_text is not None:
            edited_rows = []
            for base_line, row, kind in human_changes:
                numbers = row_numbers([row]) if row is not None else []
                edited_rows.append(dict(base_line=base_line, new_line=numbers[0] if numbers else None, kind=kind))
            batch = dict(base_version_id=version_id, edited_input=edited_text,
                         edited_input_sha256=case.digest(edited_text) if edited_text is not None else None,
                         accepted=selected, rejected=reject, sources=ids)
            version = record.add_version(lines.render(rows), parent_id=version_id, batch=batch,
                                         changes=changes, edited_lines=edited_rows, public_check=confirmation)
        for action, entries in (('accept', [dict(number=n, reason='') for n in selected]), ('reject', reject)):
            for entry in entries:
                source_id, finding = choices[entry['number']] if action == 'accept' else findings[str(entry['number'])]
                record.data['decisions'].append(dict(decision_id='dc_' + uuid4().hex[:8], source_id=source_id,
                    number=finding['number'], action=action, reason=entry['reason'].strip(), dept_confirmed=entry.get('dept_confirmed', False),
                    at=case.now(), version_id=version['id'] if version else None, base_version_id=version_id))
        if version:
            version['intent'] = add_intent(record, version)
            return version
        record.update_state()
        return deepcopy(record.data)
