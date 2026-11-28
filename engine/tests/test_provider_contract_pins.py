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
