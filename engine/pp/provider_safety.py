"""Credential redaction and narrow provider receipt schemas before persistence."""
import json
import math
import os

USAGE_FIELDS = ('input_tokens', 'output_tokens', 'prompt_tokens', 'completion_tokens',
                'cache_read_input_tokens', 'cache_creation_input_tokens')


def redact(value, secrets=()):
    values = {s for s in secrets if isinstance(s, str) and s}
    values.update(s for name, s in os.environ.items() if s and
                  any(part in name.upper() for part in ('KEY', 'TOKEN', 'SECRET', 'PASSWORD', 'LAWMAKING_OC')))
    if isinstance(value, str):
        # Text models often echo a credential inside a JSON string, including escaped characters.
        values |= {json.dumps(s, ensure_ascii=ascii_only)[1:-1] for s in values for ascii_only in (True, False)}
        for secret in sorted(values, key=len, reverse=True):
            value = value.replace(secret, '[비밀값 숨김]')
        return value
    if isinstance(value, dict):
        return {redact(k, values): redact(v, values) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, values) for v in value]
    return value


def usage(value):
    if not isinstance(value, dict):
        return None
    # Missing or malformed counts stay unknown; do not turn an untrusted receipt into a free call.
    return {k: v for k in USAGE_FIELDS if type(v := value.get(k)) is int and v >= 0}


def decision(value, questions, secrets=()):
    """Only requested typed answers and finite numeric measurements cross the cache boundary."""
    if not isinstance(value, dict) or not isinstance(value.get('answers'), dict):
        raise ValueError('provider_response_invalid')
    answers = {}
    for qid, question in questions.items():
        row = value['answers'].get(qid)
        if not isinstance(row, dict):
            continue
        kind = question.get('type')
        clean = {'type': kind}
        for field in ('noul', 'score', 'confidence'):
            number = row.get(field)
            if type(number) in (int, float) and math.isfinite(number):
                clean[field] = number
        if isinstance(row.get('choice'), str) and row['choice'] in question.get('criteria', {}):
            clean['choice'] = row['choice']
        keys = (set(question.get('criteria', {})) if kind == 'choice' else
                {str(i) for i, _ in enumerate(question.get('criteria', []))})
        if isinstance(row.get('probabilities'), dict):
            clean['probabilities'] = {k: v for k, v in row['probabilities'].items()
                if k in keys and type(v) in (int, float) and math.isfinite(v)}
        if kind == 'score' and isinstance(question.get('criteria'), list):
            clean['legend'] = {str(i): text for i, text in enumerate(question['criteria'])}
        answers[qid] = clean
    return redact({'model': value.get('model') if isinstance(value.get('model'), str) else '',
                   'answers': answers, 'usage': usage(value.get('usage')) or {}}, secrets)
