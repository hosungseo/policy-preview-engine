"""Quote destinations, pending contracts and frozen execution snapshots."""
import json
import os
from pathlib import Path
import pytest
from pp import providers, service, mcp_setup, review_experience, law_check, recipients, run_plans
from test_egm_mock_e2e import offline_env, PUBLIC


@pytest.fixture(autouse=True)
def isolate(offline_env,monkeypatch):
    monkeypatch.setenv('PP_LLM_PROVIDER','anthropic')
    monkeypatch.delenv('PP_JEV_PROVIDER',raising=False)


@pytest.mark.parametrize('vendor',['anthropic','openai','google','upstage'])
def test_review_quote_matches_provider_and_has_probe_status(vendor,monkeypatch):
    monkeypatch.setenv('PP_SENTENCE_PROVIDER',vendor)
    quote,_=review_experience.estimate('가상 접수 안내\n기간은 12월 1일입니다.',public_check=PUBLIC)
    rows=quote['recipients']
    assert {r['provider'].lower() for r in rows}=={vendor}
    assert all(r['model']==providers.resolve_config().sentence.model for r in rows)
    assert all('probe_status' in r and 'training_policy' in r for r in rows)
    assert quote['destinations']==[r['label'] for r in rows]
    assert '실측 전' in rows[0]['probe_status'] if vendor!='anthropic' else True


def test_new_vendor_change_invalidates_plan_environment(monkeypatch):
    creds=service.Credentials()
    first=run_plans.environment(creds)
    monkeypatch.setenv('PP_SENTENCE_PROVIDER','openai')
    assert first!=run_plans.environment(creds)
    monkeypatch.setenv('PP_SENTENCE_PROVIDER','anthropic')
    monkeypatch.setenv('PP_GOOGLE_BILLING_TIER','paid')
    assert first!=run_plans.environment(creds)


def test_optional_clarity_is_separate_in_all_upstage(monkeypatch):
    monkeypatch.setenv('PP_SENTENCE_PROVIDER','upstage')
    monkeypatch.setenv('PP_DECISION_PROVIDER','upstage')
    monkeypatch.setenv('PP_UPSTAGE_REGION','global')
    creds=service.Credentials(typesafe='clarity-canary',upstage='upstage-canary')
    rows=recipients.ask(creds,{'available':True})
    assert [(r['stage'],r['provider'].lower()) for r in rows]==[('reasons','upstage'),('distribution','upstage'),('clarity','typesafe')]
    assert all('국내(' not in r['label'] for r in rows)
    assert 'canary' not in json.dumps(rows)


def test_setup_is_offline_presence_not_key_validation(monkeypatch):
    monkeypatch.setenv('PP_SENTENCE_PROVIDER','openai')
    monkeypatch.setenv('OPENAI_API_KEY','openai-canary')
    setup=mcp_setup.check_setup()
    role=setup['roles']['sentence']
    assert role['provider']=='openai' and role['key_present'] is True
    assert role['key_valid']=='unknown'
    assert '실측 전' in role['probe_status']
    assert setup['ready_by_kind']['review']
    assert 'canary' not in json.dumps(setup)


def test_pending_native_decisions_are_reported_and_refused(monkeypatch):
    monkeypatch.setenv('PP_DECISION_PROVIDER','google')
    monkeypatch.setenv('GEMINI_API_KEY','fake')
    monkeypatch.setenv('ANTHROPIC_API_KEY','fake')
    setup=mcp_setup.check_setup()
    assert setup['roles']['decision']['contract_status']=='contract_pending'
    assert not setup['ready_by_kind']['ask']
    with pytest.raises(providers.ProviderError,match='provider_contract_pending'):
        mcp_setup.preflight(service.Credentials.from_env())


def test_law_quote_covers_extract_retry_when_extract_is_larger(monkeypatch):
    monkeypatch.setenv('PP_SENTENCE_PROVIDER','upstage')
    monkeypatch.setenv('PP_EGM_LAWCHECK','1')
    quote,_=law_check.estimate('가'*20000,public_check=PUBLIC)
    assert quote['estimated_cost_usd']['high']>0
    assert {r['provider'] for r in quote['recipients'] if r['stage']!='law_mcp'}=={'Upstage'}


def test_setup_does_not_misreport_anthropic_presence_for_openai(monkeypatch):
    monkeypatch.setenv('PP_SENTENCE_PROVIDER','openai')
    monkeypatch.setenv('OPENAI_API_KEY','fixture-openai')
    monkeypatch.delenv('ANTHROPIC_API_KEY',raising=False)
    setup=mcp_setup.check_setup()
    assert setup['ready_by_kind']['review']
    assert not setup['keys']['anthropic_present']
    assert setup['keys']['openai_present']


@pytest.mark.parametrize('surface',['cli','http'])
def test_provider_errors_keep_human_guidance_at_public_boundaries(monkeypatch,tmp_path,capsys,surface):
    from pp import cli,api
    from fastapi.testclient import TestClient
    monkeypatch.setenv('PP_SENTENCE_PROVIDER','excluded-fixture-vendor')
    if surface=='cli':
        policy=tmp_path/'notice.md';policy.write_text('공개된 가상 접수 안내입니다.')
        assert cli.main(['estimate',str(policy)])==2
        text=capsys.readouterr().err
    else:
        with TestClient(api.create_app()) as client:
            response=client.post('/estimate',json={'policy_text':'공개된 가상 접수 안내입니다.'})
            assert response.status_code==400
            text=response.json()['detail']
    assert '원인:' in text and '할 일:' in text and '무료 대안:' in text
    assert 'excluded-fixture-vendor' not in text
