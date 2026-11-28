"""Local, single-use research quotes; no policy text or credentials in plan files."""
import json
import re
from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
from uuid import uuid4

from . import config, filelock_util, monthly, mcp_setup, providers, provenance, recipients


def case_id(job):
    return 'deep_' + sha256(str(job.budget.path.resolve()).encode()).hexdigest()[:24]


def identity(job, selection):
    return provenance.input_hash({
        'inputs': job.meta['input_hash'], 'providers': providers.resolve_config().fingerprint,
        'stages': selection, 'limits': asdict(job.budget.limits), 'caps': monthly.settings(),
        'case_id': case_id(job),
    })


def estimate(job, selection):
    amount = job.budget.limits.max_cost_usd
    if amount is None:
        raise mcp_setup.SetupError('estimate_required')
    selected = providers.resolve_config()
    rows = [recipients._row(selected.sentence, 'research_sentences',
                           '가린 공개 문안·이름을 뺀 합성 인물·분석 지시문'),
            recipients._row(selected.decision, 'research_decisions',
                           '가린 공개 문안·이름을 뺀 합성 인물·단계별 질문과 선택지')]
    plan_id = uuid4().hex
    quote = {
        'plan_id': plan_id, 'fingerprint': identity(job, selection), 'reservation_usd': amount,
        'reservation_krw': monthly.krw(amount, monthly.settings()['rate']),
        'cap_check': monthly.cap_check(amount, case_id(job)),
        'recipients': rows, 'destinations': [row['label'] for row in rows],
        'notice': '이 금액을 실행 전체의 상한으로 먼저 예약합니다. 호출마다 바이트 기준 입력 상한과 출력 한도를 다시 검사합니다. plan_id로 실행하면 이 견적과 전송에 동의합니다.',
        'used': False,
    }
    folder = config.data_dir() / 'research-plans'
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    monthly._write(folder / (plan_id + '.json'), quote)
    return quote


@contextmanager
def consent(job, selection, plan_id):
    if not isinstance(plan_id, str) or not re.fullmatch('[a-f0-9]{32}', plan_id):
        raise mcp_setup.SetupError('estimate_required')
    path = config.data_dir() / 'research-plans' / (plan_id + '.json')
    if not path.is_file():
        raise mcp_setup.SetupError('estimate_required')
    with monthly._private(path.with_suffix('.lock')) as lock:
        filelock_util.wait_file(lock)
        try:
            try:
                plan = json.loads(path.read_text())
            except (OSError, ValueError):
                raise mcp_setup.SetupError('estimate_required') from None
            if plan.get('used') or plan.get('fingerprint') != identity(job, selection):
                raise mcp_setup.SetupError('estimate_required')
            with job.budget.scope():
                plan['used'] = True
                monthly._write(path, plan)
                job.meta['recipients'] = plan['recipients']
                yield
        finally:
            filelock_util.unlock_file(lock)
