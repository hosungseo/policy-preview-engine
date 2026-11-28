"""Ephemeral estimate plans. Store execution settings, never credentials."""
from copy import deepcopy
from dataclasses import asdict
import os
from uuid import uuid4

from . import intent_check, lines, monthly, pii_mask, prompts, service, providers, provenance

RECOMMENDATION = {'sample': 200, 'decision_sample': 3000, 'reason': '기본은 AI 반응 판단 3,000명과 문장 모델 이유 200명이며, 판단 상한은 5,000명입니다. 실제 사람 조사가 아닙니다.'}


def environment(credentials,kind="ask"):
    return {'resolved_providers': providers.resolve_config().fingerprint, 'model': service.active_model(), 'clarity_enabled': bool(credentials.typesafe),
            'decision_enabled': service.numbers.enabled(credentials) if kind=='ask' else False,
            'providers': {k: os.environ.get(k) for k in ('PP_LLM_PROVIDER', 'PP_JEV_PROVIDER', 'PP_JEV_MODEL', 'PP_PERSONA_DB', 'PP_PERSONA_SOURCE', 'PP_DATA_DIR', 'PP_KRW_PER_USD', 'PP_CASE_CAP_KRW', 'PP_MONTHLY_CAP_KRW', 'UPSTAGE_BASE_URL', 'PP_UPSTAGE_REGION', 'PP_JEV_URL')},
            'law_flag': os.environ.get('PP_EGM_LAWCHECK'), 'law_source': os.environ.get('PP_LAW_CHECK_DIR'),
            'reason_rules': provenance.input_hash(prompts.REACT_SYSTEM),
            'review_rules': ':'.join((prompts.review_fingerprint(), pii_mask.RULE, lines.RULE, intent_check.RULE))}


class Plans:
    """The owning Jobs lock protects resolve/bind, so repeated starts share one run."""
    def __init__(self):
        self.items = {}

    def estimate(self, policy_text, sample, seed, i_confirm_public, limits, conditions=None, decision_sample=None, baseline=None):
        service.validate(policy_text, sample, seed, i_confirm_public)
        normalized = asdict(service.normalize_limits(limits))
        decision_sample = service.normalize_decision_sample(decision_sample)
        quote = service.estimate(policy_text, sample, i_confirm_public=i_confirm_public, limits=normalized, conditions=deepcopy(conditions), decision_sample=decision_sample, baseline=deepcopy(baseline))
        monthly.quote(quote, normalized["max_cost_usd"])
        plan_id = uuid4().hex
        settings = dict(policy_text=policy_text, sample=sample, seed=seed,
                        i_confirm_public=i_confirm_public, limits=normalized, conditions=deepcopy(conditions), decision_sample=decision_sample, baseline=deepcopy(baseline))
        settings['kind'] = 'ask'
        self.items[plan_id] = {'settings': settings, 'environment': environment(service.Credentials.from_env()), 'run_id': None}
        return {**quote, 'plan_id': plan_id, 'seed': seed, 'recommended_sample': RECOMMENDATION,
                'plan_notice': '이 계획은 서버 재시작 때 사라집니다. 조건이 바뀌면 다시 estimate하세요. plan_id는 사용자의 유료 실행 승인 자체가 아닙니다.'}

    def resolve(self, plan_id, overrides, credentials):
        plan = self.items.get(plan_id)
        if plan is None:
            raise service.RequestError('견적 계획을 찾을 수 없습니다. 서버 재시작 또는 다른 ID일 수 있습니다. estimate로 다시 견적을 확인하세요.')
        settings = deepcopy(plan['settings'])
        for key, value in overrides.items():
            if value is not None:
                if key not in settings:
                    raise service.RequestError('확인한 견적과 실행 조건이 다릅니다. 바뀐 조건으로 estimate를 다시 호출하세요.')
                value = asdict(service.normalize_limits(value)) if key == 'limits' else service.normalize_conditions(value) if key == 'conditions' else value
                expected = service.normalize_conditions(settings[key]) if key == 'conditions' else settings[key]
                if value != expected:
                    raise service.RequestError('확인한 견적과 실행 조건이 다릅니다. 바뀐 조건으로 estimate를 다시 호출하세요.')
        try:
            current_environment = environment(credentials,settings.get("kind","ask"))
        except providers.ProviderError:
            raise service.RequestError('공급사 설정이 바뀌었습니다. estimate로 새 견적을 요청하세요.') from None
        if current_environment != plan['environment']:
            raise service.RequestError('모델·체험 모드·패널 또는 명료성 점검 설정이 바뀌었습니다. estimate를 다시 호출하세요.')
        return settings, plan['run_id']
