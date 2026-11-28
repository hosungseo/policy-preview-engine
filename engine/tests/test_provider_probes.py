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
    for vendor,count in [('anthropic',3),('upstage',8)]:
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
