"""Pinned sentence-model prices; input uncertainty selects the conservative tier."""
import os

DEFAULT = 'claude-haiku-5-5'
FALLBACK = 'claude-haiku-4-5-20251001'
# Official Anthropic pricing, confirmed 2026-11-28. USD per million tokens.
SOURCE = 'https://platform.claude.com/docs/en/about-claude/pricing'
TIERS = {DEFAULT: ((100000, (.10, .50)), (None, (.50, 2.50))),
         FALLBACK: ((None, (1.0, 5.0)),),
         'gpt-6-luna': ((None, (.10,.50)),),
         'gemini-3.5-flash-lite': ((None,(.30,2.50)),),
         'solar-mini-4': ((None,(.10,.40)),),
         'solar-mini-4-260922': ((None,(.10,.40)),)}


class Rates(tuple):
    def __new__(cls, model):
        obj = super().__new__(cls, TIERS[model][0][1])
        obj.model = model
        return obj


def selected(default=DEFAULT):
    value = (os.environ.get('PP_REACT_MODEL') or default).strip()
    return DEFAULT if value == 'haiku' else value


def rates(model):
    if model not in TIERS:
        raise ValueError('sentence model has no pinned price; select a supported model')
    return Rates(model)


def for_input(rate, input_tokens):
    """Quotes pass UTF-8 byte bounds; settlement passes actual input token usage."""
    if isinstance(rate, Rates):
        for ceiling, price in TIERS[rate.model]:
            if ceiling is None or input_tokens <= ceiling:
                return price
    return rate
