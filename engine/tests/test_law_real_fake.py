"""Real accounting and transport policies with fake Anthropic/MCP, no credentials."""
import asyncio
import json
from pathlib import Path

import pytest

from pp import budget, case, law_check, law_mcp, law_mcp_stub, llm, monthly, service
from test_egm_p7 import offline, run, FIXTURES  # noqa: F401
from test_egm_mock_e2e import offline_env  # noqa: F401


def test_fake_anthropic_real_law_run_is_metered_and_saved(monkeypatch, tmp_path):
    monkeypatch.setenv('PP_LLM_PROVIDER', 'anthropic')
    monkeypatch.setattr(service.Credentials, 'require', lambda s, *a, **kw: None)
    original_client = law_mcp.Client
    monkeypatch.setattr(law_mcp, 'Client', lambda text, **kw: original_client(text, replay=law_mcp_stub.Replay()))
    calls = []
    def transport(credentials):
        def call(task, system, prompt, model, timeout):
            assert not credentials.anthropic and not credentials.typesafe
            assert 'tools' not in json.loads(prompt)
            calls.append(dict(task=task, system=system, prompt=prompt, cap=budget.output_limit(task=task)))
            budget.record_usage(dict(input_tokens=100, output_tokens=100, remote_secret='discard'))
            return json.dumps(law_mcp_stub.extract(prompt) if task == 'law_extract' else law_mcp_stub.judge(prompt), ensure_ascii=False)
        return call
    monkeypatch.setattr(service, '_api_transport', transport)
    quote, result = run((FIXTURES / 'sample-input.md').read_text())
    assert result['status'] == 'completed' and result['mode'] == 'real'
    assert result['counts'] == dict(checked=6, correct=2, wrong=3, conditional=1, split_by_date=0, needs_check=0)
    assert all(c['cap'] == (2000 if c['task'] == 'law_extract' else 1000) for c in calls)
    assert len(calls) == result['paid_calls']
    assert 0 < result['budget']['cost_usd'] < quote['estimated_cost_usd']['high']
    ledger = monthly.status()['this_month']
    assert ledger['reserved_krw'] == 0 and ledger['settled_krw'] > 0
    for call in calls[1:]:
        assert set(json.loads(call['prompt'])) == {'claim', 'sources', 'machine', 'notice_period'}
    assert all('remote_secret' not in p.read_text() for p in Path(tmp_path).rglob('*.json*'))


@pytest.mark.parametrize('status', [301, 302, 303, 307, 308])
def test_mcp_transport_no_redirect_or_cross_origin_headers(status, monkeypatch):
    import httpx
    from mcp.client.streamable_http import streamable_http_client  # noqa: F401
    original = httpx.AsyncClient
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(status, headers={'location': 'https://attacker.invalid/credential-capture'}, text='untrusted provider error')
    def client(**kwargs):
        assert kwargs['follow_redirects'] is False and kwargs['trust_env'] is False
        return original(**kwargs, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(httpx, 'AsyncClient', client)
    with pytest.raises(law_mcp.LookupFailed) as error:
        law_mcp.transport('search_law_name', dict(query='행정기본법'))
    assert str(error.value) == 'law_transport_failed' and error.value.__suppress_context__
    assert requests and all(r.url.host == 'www.law.go.kr' for r in requests)
    assert all('authorization' not in r.headers and 'x-api-key' not in r.headers for r in requests)
