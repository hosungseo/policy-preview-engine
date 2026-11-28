"""Single-use local CLI consent receipts, containing no policy text or credentials."""
from contextlib import contextmanager
import json
import re
from uuid import uuid4

from . import config, filelock_util, mcp_setup, monthly, provenance, run_plans, service


def fingerprint(text, settings):
    return provenance.input_hash({'text': text, 'settings': settings,
        'environment': run_plans.environment(service.Credentials.from_env()),
        'caps': monthly.settings()})


def estimate(quote, text, settings):
    if mcp_setup.mock_mode():
        return quote
    plan_id = uuid4().hex
    folder = config.data_dir() / 'cli-plans'
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    monthly._write(folder / (plan_id + '.json'), {
        'fingerprint': fingerprint(text, settings), 'used': False,
    })
    return {**quote, 'plan_id': plan_id, 'seed': settings['seed'],
        'plan_notice': '비용 견적과 보내는 곳을 확인하고 같은 조건의 run --plan-id로 동의하세요. 이 계획은 한 번만 쓸 수 있습니다.'}


@contextmanager
def consent(plan_id, text, settings):
    if not isinstance(plan_id, str) or not re.fullmatch('[a-f0-9]{32}', plan_id):
        raise mcp_setup.SetupError('estimate_required')
    path = config.data_dir() / 'cli-plans' / (plan_id + '.json')
    if not path.is_file():
        raise mcp_setup.SetupError('estimate_required')
    with monthly._private(path.with_suffix('.lock')) as lock:
        filelock_util.wait_file(lock)
        reservation = None
        try:
            try:
                plan = json.loads(path.read_text())
            except (OSError, ValueError):
                raise mcp_setup.SetupError('estimate_required') from None
            if plan.get('used') or plan.get('fingerprint') != fingerprint(text, settings):
                raise mcp_setup.SetupError('estimate_required')
            reservation = monthly.reserve('ask', settings['limits']['max_cost_usd'])
            plan['used'] = True
            monthly._write(path, plan)
            yield reservation
        finally:
            if reservation and not reservation.handle.closed:
                # Normal service execution settles its own journal. A failure before it
                # opens the budget is recovered from the already-fsynced empty journal.
                reservation.close()
                monthly.cleanup()
            filelock_util.unlock_file(lock)
