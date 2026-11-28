"""Preparing M7 must be pure; the default CLI never reads a key or sends a request."""
import importlib.util
from pathlib import Path
import socket
import pytest

SPEC=importlib.util.spec_from_file_location('provider_probes',Path(__file__).parents[2]/'scripts/provider-probes.py')
probes=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probes)


def test_m7_estimates_no_key_no_network(monkeypatch):
    monkeypatch.setattr(socket.socket,'connect',lambda *a:pytest.fail('no network'))
    for vendor,count in [('anthropic',3)]:
        quote=probes.estimate(vendor)
        assert quote['calls']==count
        assert 0<quote['upper_usd']<=.05
        assert quote['reservation_krw']>0
        assert all(r['output_cap']>=0 for r in quote['requests'])
        assert quote['status']=='실측 전(검증 안 됨)'


def test_probe_run_requires_explicit_approval_flag(monkeypatch):
    monkeypatch.setattr(probes,'run',lambda *a,**k:pytest.fail('default CLI may not run'))
    assert probes.main(['anthropic'])==0


def test_probe_failure_keeps_settlement_evidence_and_stops(monkeypatch,tmp_path):
    import json
    from pp import provider_http,service
    monkeypatch.setenv('PP_LLM_PROVIDER','anthropic')
    monkeypatch.setenv('ANTHROPIC_API_KEY','fixture-probe-key')
    monkeypatch.delenv('PP_SENTENCE_PROVIDER',raising=False)
    events=[]
    def fake(*a,**kw):
        events.append(1)
        return {'stop_reason':'max_tokens','content':[],'usage':{'input_tokens':100,'output_tokens':1000}}
    monkeypatch.setattr(provider_http,'send',fake)
    output=tmp_path/'probe.json'
    assert probes.run('anthropic',output) is False
    report=json.loads(output.read_text())
    assert len(events)==1
    assert report['budget']['cost_status']=='known'
    assert report['budget']['cost_usd']>0
    assert report['error']['code']=='model_call_failed'
    assert 'fixture-probe-key' not in output.read_text()


def test_probe_preparation_enforces_authored_law_prompt_pins(monkeypatch):
    from pp import law_check,mcp_setup
    monkeypatch.setattr(law_check,'verify_pin',lambda:(_ for _ in ()).throw(mcp_setup.SetupError('feature_disabled')))
    with pytest.raises(mcp_setup.SetupError):
        probes.estimate('anthropic')


def test_probe_failure_records_safe_stop_usage_and_latency(monkeypatch,tmp_path):
    import json
    from pp import provider_http
    monkeypatch.setenv('PP_LLM_PROVIDER','anthropic')
    monkeypatch.setenv('ANTHROPIC_API_KEY','fixture-secret')
    monkeypatch.setattr(provider_http,'send',lambda *a,**kw:dict(stop_reason='max_tokens',content=[],usage={'input_tokens':100,'output_tokens':1000}))
    output=tmp_path/'diagnostics.json'
    assert probes.run('anthropic',output) is False
    row=json.loads(output.read_text())['attempts'][0]
    assert row['stop_reason']=='max_tokens'
    assert row['latency_seconds']>=0
    assert row['schema_valid'] is False
    assert row['usage']=={'input_tokens':100,'output_tokens':1000}
    assert row['origin']=='https://api.anthropic.com'
    assert 'fixture-secret' not in output.read_text()


def test_decide_beta_denial_stops_before_flash(monkeypatch,tmp_path):
    import json
    from pp import provider_http,mcp_setup
    monkeypatch.setenv('PP_LLM_PROVIDER','anthropic')
    monkeypatch.setenv('UPSTAGE_API_KEY','fixture-secret')
    selected,items=_global_decisions()
    monkeypatch.setattr(probes,'requests',lambda vendor:(selected,items))
    calls=[]
    def denied(request,*args,**kwargs):
        calls.append(request.spec.model)
        raise mcp_setup.SetupError('model_opt_in_required')
    monkeypatch.setattr(provider_http,'send',denied)
    output=tmp_path/'denied.json'
    assert probes.run('upstage',output) is False
    assert calls==['solar-decide']
    report=json.loads(output.read_text())
    assert report['error']['code']=='model_opt_in_required'
    assert report['attempts'][0]['model']=='solar-decide'
    assert report['attempts'][0]['schema_valid'] is False


def test_transport_beta_denial_keeps_actionable_message(monkeypatch,tmp_path):
    import json
    from pp import provider_http,llm
    monkeypatch.setenv('PP_LLM_PROVIDER','anthropic')
    monkeypatch.setenv('UPSTAGE_API_KEY','fixture-secret')
    selected,items=_global_decisions()
    monkeypatch.setattr(probes,'requests',lambda vendor:(selected,items))
    monkeypatch.setattr(provider_http,'send',lambda *args,**kwargs:(_ for _ in ()).throw(llm.LLMError('model_opt_in_required')))
    output=tmp_path/'beta.json'
    assert probes.run('upstage',output) is False
    report=json.loads(output.read_text())
    assert report['error']['code']=='model_opt_in_required'
    assert '조직 소유자' in report['error']['error']
    assert report['attempts'][0]['error_code']=='model_opt_in_required'


def test_probe_keeps_only_fixed_local_failure_diagnostics(monkeypatch,tmp_path):
    import json
    from pp import provider_http,llm
    monkeypatch.setenv('PP_LLM_PROVIDER','anthropic')
    monkeypatch.setenv('ANTHROPIC_API_KEY','fixture-secret')
    monkeypatch.setattr(provider_http,'send',lambda *args,**kwargs:(_ for _ in ()).throw(llm.LLMError('provider_http_400')))
    output=tmp_path/'http.json'
    assert probes.run('anthropic',output) is False
    row=json.loads(output.read_text())['attempts'][0]
    assert row['error_code']=='provider_http_400'


def _global_decisions():
    from pp import providers
    from pp.provider_adapters import native_decision
    selected=providers.resolve_config({'PP_SENTENCE_PROVIDER':'upstage','PP_DECISION_PROVIDER':'upstage'})
    requests=[]
    for model in ('solar-decide','solar-decide-flash'):
        spec=providers.resolve_config({'PP_DECISION_PROVIDER':'upstage','PP_DECISION_MODEL':model}).decision
        requests.append((native_decision.prepare(spec,{},probes.QUESTIONS),'',''))
    return selected,requests


def test_obsolete_kr_probe_bundle_refuses_before_dispatch():
    from pp import providers
    with pytest.raises(providers.ProviderError,match='provider_region_unavailable'):
        probes.estimate('upstage')
