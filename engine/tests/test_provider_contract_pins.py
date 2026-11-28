"""Fixture drift cannot silently promote a pending native decision API."""
import hashlib
import json
from importlib.resources import files
from pp import providers


def test_official_decisions_stay_pending_and_have_no_guessed_fields():
    raw=files('pp').joinpath('data/provider_contracts/native-decisions-pending.json').read_bytes()
    pin=json.loads(files('pp').joinpath('provider_contract_pin.json').read_text())
    assert hashlib.sha256(raw).hexdigest()==pin['native-decisions-pending.json']
    for contract in json.loads(raw)['contracts']:
        assert contract['official_request'] is contract['official_response'] is None
        assert contract['status']=='contract_pending'
        assert providers.resolve_config({'PP_DECISION_PROVIDER':contract['provider']}).decision.readiness=='contract_pending'


def test_sentence_request_goldens_match_the_pinned_field_contracts():
    from pp.provider_adapters import sentence
    root=files('pp').joinpath('data/provider_contracts')
    pin=json.loads(files('pp').joinpath('provider_contract_pin.json').read_text())
    raw=root.joinpath('sentence-requests.json').read_bytes()
    assert hashlib.sha256(raw).hexdigest()==pin['sentence-requests.json']
    for row in json.loads(raw)['requests']:
        role=providers.resolve_config({'PP_SENTENCE_PROVIDER':row['provider']}).sentence
        assert json.loads(sentence.prepare(role,row['task'],'system','prompt').body)==row['request']


def test_runtime_refuses_pinned_contract_drift(tmp_path,monkeypatch):
    import pytest
    import shutil
    root=tmp_path/'pp'
    root.mkdir()
    shutil.copy(files('pp').joinpath('provider_contract_pin.json'),root/'provider_contract_pin.json')
    target=root/'data/provider_contracts'
    target.mkdir(parents=True)
    for name in ('native-decisions-pending.json','sentence-requests.json'):
        target.joinpath(name).write_bytes(files('pp').joinpath('data/provider_contracts',name).read_bytes())
    target.joinpath('sentence-requests.json').write_text('{}')
    monkeypatch.setattr(providers,'contract_files',lambda:root)
    with pytest.raises(providers.ProviderError,match='provider_contract_drift'):
        providers.resolve_config({})
    assert providers.resolve_config({'PP_LLM_PROVIDER':'mock'}).mode=='mock'
