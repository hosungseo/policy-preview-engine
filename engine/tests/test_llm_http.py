"""Legacy generic HTTP endpoints are closed; loopback is decision-only."""
import pytest
from pp import llm,jev,providers


def test_openai_compatible_provider_is_not_a_legacy_escape(monkeypatch):
    monkeypatch.setenv('PP_LLM_PROVIDER','openai')
    monkeypatch.setenv('PP_LLM_BASE_URL','https://untrusted.example/v1')
    with pytest.raises(providers.ProviderError):llm.complete_json('react','s','p',model='unknown',retries=0)


def test_legacy_sentence_base_refuses_even_an_allowlisted_host(monkeypatch):
    monkeypatch.setenv('PP_LLM_PROVIDER','anthropic')
    monkeypatch.setenv('PP_LLM_BASE_URL','https://api.anthropic.com/v1')
    with pytest.raises(providers.ProviderError,match='unsupported_endpoint'):llm.provider()


def test_jev_url_override_must_be_loopback(monkeypatch):
    monkeypatch.setenv('PP_JEV_PROVIDER','api')
    monkeypatch.setenv('PP_JEV_URL','https://untrusted.example/v1/systemone')
    with pytest.raises(providers.ProviderError,match='unsupported_endpoint'):jev.evaluate('state',{},retries=0)
