"""Shared dispatch preconditions and masking, including legacy callers."""
import re
from . import budget, pii_mask, public_rules


def mask_text(text):
    # Remove a synthetic profile's explicit name from its biography too.
    # The map is local to this call; it is never returned, persisted or sent.
    names = re.findall(r'(?m)^이름: ([^\n]+)', text)
    for name in names:
        if re.fullmatch(r'[가-힣]{2,5}', name.strip()):
            text = text.replace(name.strip(), '(합성 인물)')
    text = re.sub(r'(?m)^이름: [^\n]+', '이름: (합성 인물)', text)
    return pii_mask.mask(text)[0]


def mask_payload(value):
    if isinstance(value, str):
        return mask_text(value)
    if isinstance(value, dict):
        return {key: mask_payload(item) for key, item in value.items()}
    if isinstance(value, list):
        return [mask_payload(item) for item in value]
    return value


def public_text(text, confirmed=False):
    from . import mcp_setup
    problem = public_rules.input_problem(text, confirmed)
    if problem:
        raise mcp_setup.SetupError('input_rejected', problem)
    return mask_text(text)


def require_reservation():
    from . import mcp_setup
    ledger = budget.current()
    if ledger is None or not getattr(ledger, 'monthly_reserved', False):
        raise mcp_setup.SetupError('estimate_required')
