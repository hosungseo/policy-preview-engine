"""BYOK contracts: configuration is immutable, allowlisted and secret-free."""
import dataclasses
import json
import os
from decimal import Decimal

import pytest

from pp import providers


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    for name in list(os.environ):
        if name.startswith(('PP_', 'UPSTAGE_')) or name.endswith('API_KEY'):
            monkeypatch.delenv(name, raising=False)


def test_defaults_and_prices():
    config = providers.resolve_config({})
    assert config.sentence.model == 'claude-haiku-5-5'
    assert config.decision.model == 'solar-decide'
    assert config.sentence.price.rates(100000) == (Decimal('.1'), Decimal('.5'))
    assert config.sentence.price.rates(100001) == (Decimal('.5'), Decimal('2.5'))
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.sentence.model = 'anything'


@pytest.mark.parametrize('sentence', ['anthropic', 'openai', 'google', 'upstage'])
@pytest.mark.parametrize('decision', ['typesafe', 'openai', 'google', 'upstage', 'local', 'none'])
def test_vendor_role_matrix(sentence, decision):
    env = {'PP_SENTENCE_PROVIDER': sentence, 'PP_DECISION_PROVIDER': decision}
    if decision == 'local':
        env['PP_JEV_URL'] = 'http://127.0.0.1:9911/v1/systemone'
    resolved = providers.resolve_config(env)
    assert resolved.sentence.provider == sentence
    assert resolved.decision.provider == decision
    if decision in {'openai', 'google'}:
        assert resolved.decision.readiness == 'contract_pending'
        with pytest.raises(providers.ProviderError, match='provider_contract_pending'):
            resolved.decision.require_contract()


@pytest.mark.parametrize('env', [
    {'PP_SENTENCE_PROVIDER': 'exaone'}, {'PP_SENTENCE_PROVIDER': 'naver'},
    {'PP_SENTENCE_MODEL': 'deepseek-v3'}, {'PP_DECISION_MODEL': 'solar-jev'},
    {'PP_SENTENCE_PROVIDER': 'upstage', 'PP_SENTENCE_MODEL': 'solar-mini-4-contributor'},
    {'PP_DECISION_PROVIDER': 'upstage', 'PP_DECISION_MODEL': 'solar-decide-contributor'},
    {'PP_SENTENCE_PROVIDER': 'typesafe'}, {'PP_DECISION_PROVIDER': 'anthropic'},
    {'PP_LLM_PROVIDER': 'openai'}, {'PP_LLM_PROVIDER': 'exaone'},
    {'PP_LLM_BASE_URL': 'https://evil.example/v1'},
    {'UPSTAGE_BASE_URL': 'https://kr.api.upstage.ai.evil/v1'},
])
def test_positive_allowlist(env):
    with pytest.raises(providers.ProviderError):
        providers.resolve_config(env)


@pytest.mark.parametrize('env', [
    {'PP_SENTENCE_PROVIDER': 'openai', 'PP_REACT_MODEL': 'claude-haiku-5-5'},
    {'PP_DECISION_PROVIDER': 'typesafe', 'PP_JEV_PROVIDER': 'upstage'},
    {'PP_DECISION_MODEL': 'jev-latest', 'PP_JEV_MODEL': 'solar-decide'},
    {'PP_UPSTAGE_REGION': 'kr', 'UPSTAGE_BASE_URL': 'https://api.upstage.ai/v1'},
])
def test_conflicts(env):
    with pytest.raises(providers.ProviderError, match='provider_config_conflict'):
        providers.resolve_config(env)


def test_legacy_aliases_and_region():
    config = providers.resolve_config({'PP_JEV_PROVIDER': 'upstage', 'UPSTAGE_BASE_URL': 'https://kr.api.upstage.ai/v1'})
    assert config.decision.provider == 'upstage'
    assert config.decision.origin == 'https://kr.api.upstage.ai'
    assert config.decision.readiness=='unavailable'
    assert '승인 필요' in config.decision.label
    assert '국내(' not in config.decision.label


def test_mock_does_not_read_keys_or_validate_paid_settings():
    class Env(dict):
        def get(self, name, default=None):
            assert not name.endswith('KEY')
            return super().get(name, default)
    config = providers.resolve_config(Env(PP_LLM_PROVIDER='mock', PP_SENTENCE_PROVIDER='bad', PP_JEV_URL='bad'))
    assert config.mode == config.sentence.provider == config.decision.provider == 'mock'


def test_fingerprint_binds_contract_region_price_billing_and_clarity():
    first = providers.resolve_config({})
    for env in ({'PP_SENTENCE_PROVIDER': 'openai'}, {'PP_UPSTAGE_REGION': 'kr'},
                {'PP_GOOGLE_BILLING_TIER': 'paid'}, {'TYPESAFE_API_KEY': 'not-a-real-key'}):
        assert providers.resolve_config(env).fingerprint != first.fingerprint
    assert providers.resolve_config({'ANTHROPIC_API_KEY': 'one'}).fingerprint == providers.resolve_config({'ANTHROPIC_API_KEY': 'two'}).fingerprint
    assert 'not-a-real-key' not in json.dumps(dataclasses.asdict(providers.resolve_config({'TYPESAFE_API_KEY': 'not-a-real-key'})))


def test_snapshot_survives_env_changes_and_thread_handoff(monkeypatch):
    from pp.budget import ThreadPoolExecutor
    config = providers.resolve_config({'PP_SENTENCE_PROVIDER': 'upstage'})
    with providers.use_config(config):
        monkeypatch.setenv('PP_SENTENCE_PROVIDER', 'openai')
        with ThreadPoolExecutor() as pool:
            assert pool.submit(providers.resolve_config).result() == config
    assert providers.resolve_config().sentence.provider == 'openai'


@pytest.mark.parametrize('url', ['http://10.0.0.1/v1/systemone', 'http://private.local/v1/systemone',
    'http://localhost.evil/v1/systemone', 'http://user:pass@localhost/v1/systemone',
    'http://127.0.0.1/v1/systemone?key=bad', 'http://[::ffff:192.168.1.1]/v1/systemone'])
def test_local_is_loopback_only(url):
    with pytest.raises(providers.ProviderError):
        providers.resolve_config({'PP_DECISION_PROVIDER': 'local', 'PP_JEV_URL': url})
