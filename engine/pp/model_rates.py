"""Compatibility shim: prices come from the immutable provider price snapshots."""
import os

DEFAULT='claude-haiku-5-5'
FALLBACK='claude-haiku-4-5-20251001'
SOURCE='https://platform.claude.com/docs/en/about-claude/pricing'


def _price(model):
    from .providers import PRICES
    key={'gpt-6-luna':'gpt-6-luna:sentence','solar-mini-4-260922':'solar-mini-4'}.get(model,model)
    if key not in {DEFAULT,FALLBACK,'gpt-6-luna:sentence','gemini-3.5-flash-lite','solar-mini-4'}:
        raise ValueError('sentence model has no pinned price; select a supported model')
    return PRICES[key]


class Rates(tuple):
    def __new__(cls,model):
        price=_price(model)
        obj=super().__new__(cls,map(float,price.rates()))
        obj.model,obj.price=model,price
        return obj


def selected(default=DEFAULT):
    value=(os.environ.get('PP_REACT_MODEL') or default).strip()
    return DEFAULT if value=='haiku' else value


def rates(model):
    return Rates(model)


def for_input(rate,input_tokens):
    return tuple(map(float,rate.price.rates(input_tokens))) if isinstance(rate,Rates) else rate
