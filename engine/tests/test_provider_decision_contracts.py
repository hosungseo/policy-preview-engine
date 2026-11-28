"""Native distributions, strict failures, pending seams and explicit measurement types."""
import json
import math
import pytest
from pp import decision, providers, budget, service, jev
from pp.provider_adapters import native_decision

QUESTIONS={'base':{'type':'choice','criteria':{'support':'찬성','oppose':'반대','unknown':'모름'}}}


def result(vector):
    return {'model':'untrusted', 'answers':{'base':{'type':'choice','probabilities':vector,'choice':'support'}}}


@pytest.mark.parametrize('vector', [
    {'support':-.1,'oppose':.5,'unknown':.6}, {'support':math.nan,'oppose':0,'unknown':1},
    {'support':.1,'oppose':.1,'unknown':.1}, {'support':.5,'oppose':.5},
    {'support':True,'oppose':0,'unknown':0}, {'support':.5,'oppose':.5,'unknown':0,'other':0},
])
def test_invalid_vectors_are_failures(vector):
    with pytest.raises(decision.DecisionError):
        decision.normalize(result(vector),QUESTIONS,'typesafe','jev-latest')


def test_ties_and_small_rounding():
    clean=decision.normalize(result({'support':.4999,'oppose':0,'unknown':.4999}),QUESTIONS,'typesafe','jev-latest')
    assert clean['answers']['base']['choice']=='unknown'
    assert clean['answers']['base']['probabilities']=={'support':.5,'oppose':0,'unknown':.5}
    assert clean['measurement_kind']=='native_distribution'
    assert clean['model']=='jev-latest'
    assert clean['tie_policy']=='unknown-support-oppose/1'


def test_unrequested_question_is_not_silently_stripped():
    body=result({'support':1,'oppose':0,'unknown':0});body['answers']['evil']={}
    with pytest.raises(decision.DecisionError):
        decision.normalize(body,QUESTIONS,'typesafe','jev-latest')


@pytest.mark.parametrize('provider',['openai','google'])
def test_native_pending_never_prepares_or_sends(provider):
    config=providers.resolve_config({'PP_DECISION_PROVIDER':provider})
    with pytest.raises(providers.ProviderError,match='provider_contract_pending'):
        native_decision.prepare(config.decision,{},QUESTIONS)


@pytest.mark.parametrize('provider',['typesafe','upstage','local'])
def test_typed_contract(provider):
    env={'PP_DECISION_PROVIDER':provider,'PP_JEV_URL':'http://127.0.0.1:9911/v1/systemone'} if provider=='local' else {'PP_DECISION_PROVIDER':provider}
    spec=providers.resolve_config(env).decision
    req=native_decision.prepare(spec,{'policy':'masked'},QUESTIONS)
    assert json.loads(req.body)=={'state':{'policy':'masked'},'model':spec.model,'questions':QUESTIONS}
    assert req.output_cap==0
    assert req.receipt()['measurement_kind']=='native_distribution'


def test_logprob_and_onehot_are_explicit_and_strict():
    assert decision.from_logprobs({'support':math.log(.6),'oppose':math.log(.3),'unknown':math.log(.1)})==pytest.approx({'support':.6,'oppose':.3,'unknown':.1})
    with pytest.raises(decision.DecisionError):
        decision.from_logprobs({'support':0})
    assert decision.from_word(' 모름 ')['unknown']==1
    with pytest.raises(decision.DecisionError):
        decision.from_word('모름입니다')


def test_ask_key_context_keeps_upstage_and_clarity_separate(monkeypatch):
    monkeypatch.setenv('PP_SENTENCE_PROVIDER','upstage')
    monkeypatch.setenv('PP_DECISION_PROVIDER','upstage')
    monkeypatch.delenv('PP_LLM_PROVIDER',raising=False)
    creds=service.Credentials(typesafe='clarity-canary',upstage='solar-canary')
    with providers.use_config(providers.resolve_config()), jev.ask_transport(creds):
        assert jev.provider()=='upstage'
        assert jev.api_key()=='solar-canary'
        assert not jev.cache_enabled()
        with jev.use_key(creds.typesafe):
            assert jev.provider()=='api'
            assert jev.api_key()=='clarity-canary'
        assert jev.provider()=='upstage'


def test_beta_opt_in_stays_actionable_when_distribution_fails(monkeypatch):
    from pp import numbers,mcp_setup
    monkeypatch.setattr(jev,'evaluate',lambda *a,**k:(_ for _ in ()).throw(jev.JevError('model_opt_in_required')))
    person={'uuid':'fictional-1','age':40,'province':'서울','profile':'공개 시험용 가상 인물','sex':'여자'}
    with pytest.raises(jev.JevError) as caught:
        numbers.judge('가상 정책안',[person])
    error=mcp_setup.error_payload(caught.value)
    assert error['code']=='model_opt_in_required'
    assert error['requested_n']==1 and error['completed_n']==0
    assert 'Upstage' in error['next_action']


def test_cache_identity_separates_origin_and_option_order():
    global_spec=providers.resolve_config({'PP_DECISION_PROVIDER':'upstage'}).decision
    kr_spec=providers.resolve_config({'PP_DECISION_PROVIDER':'upstage','PP_UPSTAGE_REGION':'kr'}).decision
    original=native_decision.prepare(global_spec,{},QUESTIONS)
    with pytest.raises(providers.ProviderError,match='provider_region_unavailable'):
        native_decision.prepare(kr_spec,{},QUESTIONS)
    from dataclasses import replace
    assert original.cache_key!=replace(original,spec=kr_spec).cache_key
    from copy import deepcopy
    reversed_=deepcopy(QUESTIONS)
    reversed_['base']['criteria']=dict(reversed(list(reversed_['base']['criteria'].items())))
    assert original.cache_key!=native_decision.prepare(global_spec,{},reversed_).cache_key
