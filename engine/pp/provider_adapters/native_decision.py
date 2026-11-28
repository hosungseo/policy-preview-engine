"""System One contract. Unpinned Decisions APIs deliberately have no wire fields."""
import hashlib
import json
from .. import providers, provider_http, decision, budget


def prepare(spec,state,questions):
    from .. import paid_boundary
    state,questions=paid_boundary.mask_payload(state),paid_boundary.mask_payload(questions)
    spec.require_contract()
    if spec.provider not in {'typesafe','upstage','local'}:
        raise providers.ProviderError('provider_contract_pending')
    body=json.dumps({'state':state,'model':spec.model,'questions':questions},ensure_ascii=False).encode()
    payload=body if spec.provider=='upstage' else [state,questions]
    return providers.PreparedRequest(spec,'decision',body,0,spec.token_bound.bound(payload),hashlib.sha256(b'systemone-typed/1').hexdigest())


def evaluate(spec,credentials,state,questions,timeout=60):
    prepared=prepare(spec,state,questions)
    with budget.attempt('jev:decision',[state,questions],prepared=prepared):
        raw=provider_http.send(prepared,credentials.key_for(spec.provider),timeout=timeout)
        # Usage is charged even when the answer fails strict distribution validation.
        from .. import provider_safety
        budget.record_usage(provider_safety.usage(raw.get('usage')))
        result=decision.normalize(raw,questions,spec.provider,spec.model,credentials.secrets())
    budget.check_output(json.dumps(result,ensure_ascii=False))
    return result
