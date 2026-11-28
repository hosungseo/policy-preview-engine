"""Closure regressions and the Haiku 5.5 short structured-task contract (offline)."""
import io
import json
import logging
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from pp import budget, config, data_paths, filelock_util, law_check, law_mcp, llm, mcp_setup, service
from test_egm_mock_e2e import offline_env  # noqa: F401

@pytest.fixture(autouse=True)
def isolate(offline_env):
    pass


def response(monkeypatch, payload):
    calls = []
    def open_(request, **kw):
        calls.append((dict(request.header_items()), json.loads(request.data)))
        return io.BytesIO(json.dumps(payload).encode())
    monkeypatch.setattr(service, '_anthropic_open', open_)
    return calls


def test_haiku55_request_and_content_free_diagnostics(monkeypatch, caplog):
    monkeypatch.delenv('PP_REACT_MODEL', raising=False)
    calls = response(monkeypatch, {'stop_reason':'end_turn', 'usage':{'input_tokens':12,'output_tokens':8},
        'content':[{'type':'thinking','thinking':'PRIVATE_THOUGHT'},{'type':'text','text':'{"ok":true}'}]})
    with caplog.at_level(logging.INFO):
        assert service._api_transport(service.Credentials())('react','system','prompt',config.REACT_MODEL,10) == '{"ok":true}'
    headers, body = calls[0]
    assert body['model'] == 'claude-haiku-5-5'
    assert body['thinking'] == {'type':'disabled'}
    assert body['output_config']['effort'] == 'low'
    assert body['output_config']['format']['type']=='json_schema'
    assert not {'temperature','top_p','top_k'} & body.keys()
    assert [m['role'] for m in body['messages']] == ['user']
    assert headers['Anthropic-version'] == '2023-06-01'
    assert 'PRIVATE_THOUGHT' not in caplog.text
    assert any(getattr(r,'stop_reason',None)=='end_turn' and getattr(r,'non_text_block_types',None)==['thinking'] for r in caplog.records)


def test_truncated_json_error_retains_usage(monkeypatch):
    response(monkeypatch, {'stop_reason':'max_tokens','usage':{'input_tokens':30,'output_tokens':1024},'content':[]})
    monkeypatch.setattr(llm.time, 'sleep', lambda _:None)
    ledger = budget.Budget(budget.Limits(max_retries=0,max_cost_usd=1))
    with ledger.scope(), budget.use_prices(service.model_prices()), llm.use_transport(service._api_transport(service.Credentials()),provider_name='anthropic'):
        with pytest.raises(llm.LLMError, match='provider_output_truncated'):
            llm.complete_json('react','s','p',model='claude-haiku-5-5')
    assert ledger.snapshot()['cost_status'] == 'known'
    assert ledger.snapshot()['attempts'][0]['usage']['output_tokens'] == 1024


def test_fallback_model_routes_and_prices_together(monkeypatch):
    monkeypatch.setenv('PP_REACT_MODEL','claude-haiku-4-5-20251001')
    calls=response(monkeypatch,{'stop_reason':'end_turn','content':[{'type':'text','text':'{}'}]})
    service._api_transport(service.Credentials())('react','s','p',config.REACT_MODEL,10)
    assert calls[0][1]['model']=='claude-haiku-4-5-20251001'
    assert service.model_prices()['llm']==(1,5)
    assert 'thinking' not in calls[0][1]


def test_price_tier_reserves_by_byte_bound_and_settles_actual_tokens():
    from pp import model_rates
    rates=model_rates.rates('claude-haiku-5-5')
    limits=budget.Limits(max_cost_usd=1,max_retries=0)
    payload=['s','한'*34000]
    bound=len(json.dumps(payload,ensure_ascii=False).encode())+1024
    assert bound>100000
    assert budget.call_reservation('react',payload,rates,limits=limits)==pytest.approx((bound*.5+1024*2.5)/1e6)
    for actual,expected in ((99999,.0100049),(100001,.0500255)):
        ledger=budget.Budget(limits)
        with ledger.scope(), budget.use_prices({'llm':rates}), ledger.attempt('llm:react',payload):
            budget.record_usage({'input_tokens':actual,'output_tokens':10})
        assert ledger.snapshot()['cost_usd']==pytest.approx(expected)


def test_all_default_sentence_slots_and_fingerprint_bind_model(monkeypatch):
    from pp import model_rates, prompts
    monkeypatch.delenv('PP_REACT_MODEL',raising=False)
    assert config.REACT_MODEL==config.SYNTH_MODEL=='claude-haiku-5-5'
    first=prompts.review_fingerprint()
    monkeypatch.setenv('PP_REACT_MODEL','claude-haiku-4-5-20251001')
    assert prompts.review_fingerprint()!=first


def test_pinned_cost_evidence_matches_live_quote_and_fingerprint(monkeypatch):
    from pp import prompts, review_experience
    from test_egm_mock_e2e import PUBLIC
    monkeypatch.setenv('PP_LLM_PROVIDER','anthropic')
    monkeypatch.setenv('PP_EGM_LAWCHECK','1')
    evidence=json.loads((Path(__file__).parent/'fixtures/haiku55-cost.json').read_text())
    assert prompts.review_fingerprint()==evidence['review_fingerprint']
    assert review_experience.estimate('가'*2000, public_check=PUBLIC)[0]['estimated_cost_usd']==evidence['review']
    assert law_check.estimate('가'*2000, public_check=PUBLIC)[0]['estimated_cost_usd']==evidence['law']


def test_default_solar_ask_cost_evidence_matches_quote(monkeypatch):
    monkeypatch.setenv('PP_LLM_PROVIDER','anthropic')
    monkeypatch.delenv('PP_JEV_PROVIDER',raising=False)
    monkeypatch.setenv('UPSTAGE_API_KEY','offline-presence-only')
    evidence=json.loads((Path(__file__).parent/'fixtures/haiku55-cost.json').read_text())
    for n,key in ((3000,'ask'),(5000,'ask_5000')):
        quote=service.estimate('가'*2000,200,decision_sample=n,credentials=service.Credentials(anthropic='fixture',upstage='fixture'))
        assert quote['estimated_cost_usd']==evidence[key]
        assert quote['stages']['distribution']['model']=='solar-decide'
