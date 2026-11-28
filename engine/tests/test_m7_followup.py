"""Observed M7 capability gates and the approved global Solar default."""
import os
import pytest
from pp import providers,service,mcp_setup,recipients
from pp.provider_adapters import sentence,native_decision

@pytest.fixture(autouse=True)
def isolate(monkeypatch,tmp_path):
    for key in list(os.environ):
        if key.startswith(('PP_','UPSTAGE_')) or key.endswith('API_KEY'):monkeypatch.delenv(key,raising=False)
    monkeypatch.setenv('PP_DATA_DIR',str(tmp_path/'data'))


def test_default_global_solar_has_dated_probe_and_price():
    selected=providers.resolve_config({})
    assert (selected.decision.provider,selected.decision.model,selected.decision.origin)==('upstage','solar-decide','https://api.upstage.ai')
    assert selected.decision.price.rates()==(__import__('decimal').Decimal('.1'),0)
    assert 'probe-verified' in selected.decision.probe_status and '2026-11-28' in selected.decision.probe_status
    assert '국내' not in selected.decision.label
    assert providers.resolve_config({'PP_DECISION_PROVIDER':'typesafe'}).decision.probe_status=='실측 전(검증 안 됨)'
    assert 'probe-verified' not in providers.resolve_config({'PP_DECISION_MODEL':'solar-decide-flash'}).decision.probe_status


@pytest.mark.parametrize('role',['sentence','decision'])
def test_current_key_kr_unavailable_before_any_request(role,monkeypatch):
    monkeypatch.setenv('PP_UPSTAGE_REGION','kr')
    monkeypatch.setenv('PP_SENTENCE_PROVIDER','upstage')
    monkeypatch.setenv('UPSTAGE_API_KEY','fixture-presence-only')
    spec=getattr(providers.resolve_config(),role)
    with pytest.raises(providers.ProviderError,match='provider_region_unavailable'):
        spec.require_contract()
    status=mcp_setup.check_setup()['roles'][role]
    assert not status['configuration_ready']
    assert status['contract_status']=='unavailable'
    assert '2026-11-28' in status['probe_status']
    assert '국내' not in status['destination']


def test_korean_profile_is_unavailable_without_any_domestic_claim(monkeypatch):
    from ppservice import profile
    monkeypatch.setenv('PP_SENTENCE_PROVIDER','upstage')
    monkeypatch.setenv('PP_DECISION_PROVIDER','upstage')
    monkeypatch.setenv('PP_UPSTAGE_REGION','kr')
    got=profile.current()
    assert got['kind']=='unavailable'
    assert '사용 불가' in got['label']
    assert '국내' not in str(got)


def test_solar_default_quote_and_consent_use_same_price_and_destination(monkeypatch):
    from pp import numbers
    monkeypatch.setenv('UPSTAGE_API_KEY','fixture-only')
    creds=service.Credentials(anthropic='fixture-only',upstage='fixture-only')
    result=numbers.plan('가'*2000,200,3000,creds)
    assert result['model']=='solar-decide' and result['provider']=='upstage'
    assert result['estimated_cost_usd']=={'low':1.845,'high':7.38}
    row=next(r for r in recipients.ask(creds,result) if r['stage']=='distribution')
    assert row['provider']=='Upstage' and row['model']=='solar-decide'
    assert '국내' not in row['label'] and '해외 전송' in row['label'] and '미국 AWS' in row['label']
    assert '학습에 사용하지' in row['training_policy']
    assert row['training_policy_source'].endswith('/solar-decide')


def test_unavailable_kr_cannot_be_promoted_by_forged_request(monkeypatch):
    from dataclasses import replace
    from pp import provider_http
    spec=providers.resolve_config({'PP_SENTENCE_PROVIDER':'upstage','PP_UPSTAGE_REGION':'kr'}).sentence
    request=providers.PreparedRequest(replace(spec,readiness='verified'),'react',b'{}',100,1024,'')
    monkeypatch.setattr(provider_http,'connection',lambda *a,**kw:pytest.fail('KR dispatch forbidden'))
    with pytest.raises(providers.ProviderError,match='provider_region_unavailable'):
        provider_http.send(request,'fixture-only',timeout=1)


def test_unavailable_korean_launcher_never_starts_server(tmp_path):
    import subprocess
    from pathlib import Path
    script=tmp_path/'scripts/serve-profile.sh';script.parent.mkdir()
    script.write_text((Path(__file__).parents[2]/'scripts/serve-profile.sh').read_text())
    result=subprocess.run(['bash',str(script),'korean'],env={'PATH':os.environ['PATH']},capture_output=True,text=True)
    assert result.returncode==2
    assert '사용 불가' in result.stderr and '2026-11-28' in result.stderr
    assert '국내' not in result.stderr


def test_archived_free_result_keeps_jev_and_historical_date():
    from pp import archived_examples
    result=archived_examples.load('subway-free-ride')
    assert result['numbers']['judge_model']=='Jev' if 'numbers' in result else 'Jev' in str(result)
    assert '2026-09-23' in result['trial_notice'] and 'Jev' in result['trial_notice']


def test_service_settings_share_the_solar_default():
    from ppservice import settings
    assert settings.load().jev_provider=='upstage'
    assert settings.jev_price_per_m_input()==.1


def test_legacy_decision_path_also_refuses_unapproved_kr(monkeypatch):
    from pp import jev
    monkeypatch.setenv('PP_JEV_PROVIDER','upstage')
    monkeypatch.setenv('PP_UPSTAGE_REGION','kr')
    monkeypatch.setenv('UPSTAGE_API_KEY','fixture-presence-only')
    monkeypatch.setattr(jev.net,'post',lambda *a,**kw:pytest.fail('KR forbidden'))
    with pytest.raises(jev.JevError,match='provider_region_unavailable'):
        jev.evaluate({}, {'q':{'type':'choice','criteria':{'support':'찬성','oppose':'반대','unknown':'모름'}}},retries=0)
