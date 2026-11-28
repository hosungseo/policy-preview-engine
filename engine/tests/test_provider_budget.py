"""Prepared wire requests are reserved durably and settled at their own price."""
import json
import pytest
from pp import providers,budget
from pp.provider_adapters import sentence


def test_prepared_attempt_fsync_before_dispatch(tmp_path):
    request=sentence.prepare(providers.resolve_config({'PP_SENTENCE_PROVIDER':'upstage'}).sentence,'react','s','p')
    path=tmp_path/'budget.json'
    ledger=budget.Budget(budget.Limits(max_cost_usd=1),path)
    with ledger.scope(),ledger.attempt('llm:react',['wrong'],prepared=request):
        rows=path.with_suffix('.attempts.jsonl').read_text()
        assert 'reserved_input' in rows and 'solar-mini-4' in rows
        budget.record_usage({'input_tokens':100,'output_tokens':50})
    entry=ledger.snapshot()['attempts'][0]
    assert entry['reserved_usd']==request.reservation
    assert entry['cost_usd']==pytest.approx(.00003)
    assert entry['provider']=='upstage'


def test_unknown_usage_retains_full_reservation():
    request=sentence.prepare(providers.resolve_config({'PP_SENTENCE_PROVIDER':'google'}).sentence,'react','s','p')
    ledger=budget.Budget()
    with ledger.scope(),ledger.attempt('llm:react',[],prepared=request):
        budget.record_usage({'input_tokens':1})
    assert ledger.snapshot()['cost_usd']==request.reservation
    assert ledger.snapshot()['cost_status']=='unknown'


def test_overrun_is_recorded_and_blocks_next_call():
    request=sentence.prepare(providers.resolve_config({'PP_SENTENCE_PROVIDER':'openai'}).sentence,'react','s','p')
    ledger=budget.Budget()
    with ledger.scope():
        with ledger.attempt('llm:react',[],prepared=request):
            budget.record_usage({'input_tokens':100000,'output_tokens':1024})
        assert ledger.snapshot()['attempts'][0]['overrun']
        with pytest.raises(budget.BudgetExceeded):
            with ledger.attempt('llm:react',[],prepared=request):
                pytest.fail('overrun must stop dispatch')


def test_legacy_price_shim_reads_registry_and_keeps_rate_snapshot(monkeypatch):
    from dataclasses import replace
    from pp import model_rates
    first=model_rates.rates(model_rates.DEFAULT)
    price=providers.PRICES[model_rates.DEFAULT]
    monkeypatch.setitem(providers.PRICES,model_rates.DEFAULT,replace(price,input='.12'))
    assert model_rates.rates(model_rates.DEFAULT)==(.12,.5)
    assert model_rates.for_input(first,100)==(.1,.5)


def test_usage_cannot_exceed_the_exact_prepared_cap():
    request=sentence.prepare(providers.resolve_config({'PP_SENTENCE_PROVIDER':'google'}).sentence,'react','s','p',budget.Limits(max_output_tokens=100))
    ledger=budget.Budget()
    with ledger.scope():
        with pytest.raises(budget.BudgetExceeded):
            with ledger.attempt('llm:react',[],prepared=request):
                budget.record_usage({'input_tokens':100,'output_tokens':101})
    assert ledger.stopped
    assert ledger.snapshot()['attempts'][0]['usage']['output_tokens']==101
