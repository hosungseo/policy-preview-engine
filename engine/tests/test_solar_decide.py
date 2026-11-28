from planned_helpers import fake_provider_http
import json

import pytest

from pp import jev
from ppservice import jobs, settings


def answer(value=0.5):
    return json.dumps({
        "answers": {"q": {"type": "noul", "noul": value}},
        "usage": {"input_tokens": 1000, "output_tokens": 12},
    }).encode()


def test_upstage_routes_solar_decide_request_and_only_uses_upstage_key(monkeypatch, paid_provider):
    monkeypatch.setenv("PP_JEV_PROVIDER", "upstage")
    monkeypatch.setenv("UPSTAGE_API_KEY", "solar_test_key")
    monkeypatch.setenv("TYPESAFE_API_KEY", "must_not_leave_here")
    monkeypatch.setenv("PP_JEV_URL", "https://untrusted.example/systemone")
    captured = {}

    def fake_post(url, body, *, headers, timeout):
        captured["url"] = url
        captured["authorization"] = headers.get("Authorization")
        captured["body"] = json.loads(body)
        return answer().decode()

    fake_provider_http(monkeypatch, fake_post)
    out = jev.evaluate({"persona": "p"}, {"q": {"type": "noul", "instructions": "x"}}, cache=False)

    assert captured == {
        "url": "https://api.upstage.ai/v1/systemone",
        "authorization": "Bearer solar_test_key",
        "body": {
            "state": {"persona": "p"},
            "model": "solar-decide",
            "questions": {"q": {"type": "noul", "instructions": "x"}},
        },
    }
    assert out["usage"] == {"input_tokens": 1000, "output_tokens": 12}


def test_upstage_cost_is_dynamic_for_existing_jobs_import(monkeypatch):
    monkeypatch.setenv("PP_JEV_PROVIDER", "upstage")
    assert jev.cost_usd(1_000_000) == 0.1
    # jobs reads the current provider price at calculation time.
    assert jobs.jev_price_per_m_input() == 0.1
    assert settings.jev_price_per_m_input() == 0.1


def test_cache_isolated_by_endpoint(tmp_path, monkeypatch, paid_provider):
    monkeypatch.setenv("PP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PP_JEV_CACHE", "1")
    monkeypatch.delenv("PP_JEV_MODEL", raising=False)
    monkeypatch.setenv("TYPESAFE_API_KEY", "typesafe_key")
    calls = []

    def fake_post(url, body, *, headers, timeout):
        calls.append(url)
        return answer(len(calls) / 10).decode()

    fake_provider_http(monkeypatch, fake_post)
    q = {"q": {"type": "noul", "instructions": "x"}}

    monkeypatch.setenv("PP_JEV_PROVIDER", "api")
    first = jev.evaluate("state", q)
    monkeypatch.setenv("PP_JEV_PROVIDER", "upstage")
    monkeypatch.delenv("PP_JEV_MODEL", raising=False)
    monkeypatch.setenv("UPSTAGE_API_KEY", "solar_key")
    second = jev.evaluate("state", q)
    cached = jev.evaluate("state", q)

    assert calls == ["https://api.typesafe.ai/v1/systemone", "https://api.upstage.ai/v1/systemone", "https://api.upstage.ai/v1/systemone"]
    assert first["answers"]["q"]["noul"] == 0.1
    assert cached["answers"]["q"]["noul"] == .3
    assert second["answers"]["q"]["noul"] == 0.2


def test_upstage_without_key_is_unavailable(monkeypatch, paid_provider):
    monkeypatch.setenv("PP_JEV_PROVIDER", "upstage")
    monkeypatch.delenv("UPSTAGE_API_KEY", raising=False)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("PP_JEV_URL", raising=False)

    assert not jev.available()
    with pytest.raises(Exception, match="UPSTAGE_API_KEY"):
        jev.evaluate("state", {"q": {"type": "noul", "instructions": "x"}}, cache=False)


def test_custom_endpoint_keeps_legacy_api_compatibility_without_typesafe_key(monkeypatch, paid_provider):
    monkeypatch.setenv("PP_JEV_PROVIDER", "api")
    monkeypatch.setenv("PP_JEV_URL", "http://127.0.0.1:9010/v1/systemone")
    monkeypatch.setenv("PP_JEV_API_KEY", "custom_key")
    monkeypatch.setenv("PP_JEV_MODEL", "tev1:4b")
    monkeypatch.setenv("TYPESAFE_API_KEY", "must_not_leave_here")
    captured = {}

    def fake_post(url, body, *, headers, timeout):
        captured.update(url=url, authorization=headers.get("Authorization"), body=json.loads(body))
        return answer().decode()

    fake_provider_http(monkeypatch, fake_post)
    assert jev.available()
    jev.evaluate("state", {"q": {"type": "noul", "instructions": "x"}}, cache=False)
    assert captured["url"] == "http://127.0.0.1:9010/v1/systemone"
    assert captured["authorization"] == "Bearer custom_key"
    assert captured["body"]["model"] == "tev1:4b"


def test_solar_decide_flash_is_a_model_choice_on_the_same_endpoint(monkeypatch, paid_provider):
    monkeypatch.setenv("PP_JEV_PROVIDER", "upstage")
    monkeypatch.setenv("PP_JEV_MODEL", "solar-decide-flash")
    monkeypatch.setenv("UPSTAGE_API_KEY", "solar_test_key")
    captured = {}

    def fake_post(url, body, *, headers, timeout):
        captured.update(url=url, authorization=headers.get("Authorization"), body=json.loads(body))
        return answer().decode()

    fake_provider_http(monkeypatch, fake_post)
    jev.evaluate({"persona": "p"}, {"q": {"type": "noul", "instructions": "x"}}, cache=False)
    assert captured["url"] == "https://api.upstage.ai/v1/systemone"
    assert captured["authorization"] == "Bearer solar_test_key"
    assert captured["body"]["model"] == "solar-decide-flash"


@pytest.mark.parametrize(("name", "price"), [("solar-decide", 0.1), ("solar-decide-flash", 0.1),
                                              ("solar-decide-flash", 0.1)])
def test_upstage_price_follows_the_listed_model_table(monkeypatch, name, price):
    monkeypatch.setenv("PP_JEV_PROVIDER", "upstage")
    monkeypatch.setenv("PP_JEV_MODEL", name)
    assert jev.upstage_price_per_m_input() == price
    assert jev.price_per_m_input() == price
    assert settings.jev_price_per_m_input() == price
    assert jobs.jev_price_per_m_input() == price


def test_default_provider_and_price_follow_global_solar_decision(monkeypatch):
    for key in ("PP_JEV_PROVIDER", "PP_JEV_MODEL", "PP_LLM_PROVIDER"):
        monkeypatch.delenv(key, raising=False)
    assert jev.provider() == "upstage" and jev.model() == "solar-decide"
    assert jev.price_per_m_input() == 0.1
    assert jev.PRICE_PER_M_INPUT == 0.042  # explicit TypeSafe fallback price stays pinned
    monkeypatch.setenv("PP_JEV_PROVIDER", "upstage")
    assert jev.model() == "solar-decide"


def test_beta_opt_in_403_names_the_consent_page_without_retrying(monkeypatch, paid_provider):
    monkeypatch.setenv("PP_JEV_PROVIDER", "upstage")
    monkeypatch.setenv("PP_JEV_MODEL", "solar-decide-flash")
    monkeypatch.setenv("UPSTAGE_API_KEY", "solar_test_key")
    calls = []

    def fake_post(url, body, *, headers, timeout):
        calls.append(url)
        raise jev.net.HTTPError(403, {}, b'{"error":{"type":"model_opt_in_required","message":"agree first"}}')

    fake_provider_http(monkeypatch, fake_post)
    with pytest.raises(jev.JevError) as info:
        jev.evaluate("state", {"q": {"type": "noul", "instructions": "x"}}, cache=False)
    assert len(calls) == 1
    message = str(info.value)
    assert message == "model_opt_in_required"
    from pp import mcp_copy
    assert "console.upstage.ai/model-access" in mcp_copy.error(message)
    assert "solar_test_key" not in message
