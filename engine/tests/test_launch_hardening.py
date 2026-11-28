"""Offline regressions for G02/G07/G08/G09/G10 at the public and legacy boundaries."""
import json
import traceback
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

from pp import budget, config, jev, llm, mcp_setup, net, service

CANARY = 'fictional-credential-canary-987654321'


def formatted(exc):
    return ''.join(traceback.format_exception(exc)) + repr(vars(exc))


@pytest.mark.parametrize('status', [302, 307, 308, 400, 403, 429, 500])
def test_net_error_keeps_no_body_or_secret_headers(monkeypatch, status):
    monkeypatch.setattr(httpx, 'request', lambda *a, **kw: httpx.Response(status,
        content=CANARY.encode(), headers={'x-secret': CANARY, 'retry-after': '1'}))
    with pytest.raises(net.HTTPError) as caught:
        net.post('https://untrusted.invalid/v1', b'{}', headers={'Authorization': CANARY})
    assert CANARY not in formatted(caught.value)
    assert 'x-secret' not in caught.value.headers


def test_net_transport_error_has_no_remote_traceback(monkeypatch):
    def fail(*a, **kw):
        raise httpx.ConnectError('https://bad.invalid/?key=' + CANARY)
    monkeypatch.setattr(httpx, 'request', fail)
    with pytest.raises(net.NetError) as caught:
        net.get('https://bad.invalid')
    assert CANARY not in formatted(caught.value)


@pytest.mark.parametrize('adapter', ['openai', 'exaone', 'cli', 'parser', 'validator'])
def test_legacy_llm_error_never_exports_provider_text(monkeypatch, adapter):
    monkeypatch.setenv('PP_LLM_PROVIDER', adapter if adapter in {'openai', 'exaone'} else 'cli')
    monkeypatch.setenv('PP_LLM_BASE_URL', 'https://fake.invalid/v1')
    monkeypatch.setenv('PP_LLM_MODEL', 'fake')
    monkeypatch.setenv('PP_EXAONE_LOCAL_ONLY', '1')
    monkeypatch.setenv('EXAONE_API_KEY', CANARY)
    monkeypatch.setattr(llm.time, 'sleep', lambda *a: None)
    if adapter in {'openai', 'exaone'}:
        monkeypatch.setattr(net, 'post', lambda *a, **kw: json.dumps({'unexpected': CANARY}))
    elif adapter == 'cli':
        from types import SimpleNamespace
        monkeypatch.setattr(llm.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=1, stderr=CANARY))
    else:
        monkeypatch.setattr(llm, '_call', lambda *a: CANARY if adapter == 'parser' else '{}')
    def validate(data):
        raise ValueError(CANARY)
    with pytest.raises(llm.LLMError) as caught:
        llm.complete_json('react', 'system', 'prompt', model=config.REACT_MODEL,
                          retries=0, validate=validate if adapter == 'validator' else None)
    assert CANARY not in formatted(caught.value)


def test_jev_whitelists_success_cache_and_numeric_usage(tmp_path, monkeypatch):
    monkeypatch.setenv('PP_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('PP_JEV_PROVIDER', 'api')
    monkeypatch.setenv('PP_JEV_CACHE', '1')
    monkeypatch.setenv('TYPESAFE_API_KEY', CANARY)
    monkeypatch.setattr(net, 'post', lambda *a, **kw: json.dumps(dict(
        headers={'authorization': CANARY}, debug=CANARY, model='jev-latest',
        answers={'q': dict(type='noul', noul=.5, debug=CANARY), 'secret': CANARY},
        usage={'input_tokens': 10, 'output_tokens': 2, 'debug': CANARY})))
    out = jev.evaluate('state', {'q': {'type': 'noul', 'instructions': 'x'}}, retries=0)
    assert CANARY not in json.dumps(out)
    assert out['answers'] == {'q': {'type': 'noul', 'noul': .5}}
    with jev._cache_lock:
        cached = jev._cache().execute('SELECT body FROM answers').fetchall()
    assert CANARY not in str(cached)


def test_attempt_journal_stores_only_numeric_usage(tmp_path):
    path = tmp_path / 'budget.json'
    with budget.Budget(budget.Limits(max_cost_usd=1), path=path).scope() as ledger:
        with budget.attempt('llm:react', ['text']):
            budget.record_usage({'input_tokens': 10, 'output_tokens': 2, 'debug': CANARY,
                                 'cache_read_input_tokens': CANARY})
    assert CANARY not in str(ledger.entries)
    assert all(CANARY not in p.read_text() for p in tmp_path.iterdir() if p.suffix != '.lock')


@pytest.mark.parametrize('url', ['https://kr.attacker.invalid/v1', 'https://anything.kr/v1',
    'https://kr.api.upstage.ai.attacker.invalid/v1', 'http://kr.api.upstage.ai/v1',
    'https://kr.api.upstage.ai:9443/v1'])
def test_domestic_requires_verified_region(url):
    assert not jev.is_korean_host(url)


@pytest.mark.parametrize('url', ['http://10.attacker.invalid', 'http://192.168.attacker.invalid',
    'http://172.16.attacker.invalid', 'http://office.local', 'http://private-dns'])
def test_private_hostname_is_not_local(url):
    from ppservice import profile
    assert not profile._is_local(url)


@pytest.mark.parametrize('url', ['http://127.0.0.2', 'http://[::1]', 'http://10.1.2.3', 'http://192.168.0.1'])
def test_literal_private_ips_are_parsed(url):
    from ppservice import profile
    assert profile._is_local(url)


@contextmanager
def redirect_pair(status):
    hits = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            hits.append((self.server.server_port, dict(self.headers)))
            self.send_response(status if self.server is origin else 200)
            if self.server is origin:
                self.send_header('Location', f'http://127.0.0.1:{target.server_port}/stolen')
            self.end_headers()
            self.wfile.write(b'{}')
        do_GET = do_POST
        def log_message(self, *a):
            pass
    target = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    origin = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threads = [Thread(target=s.serve_forever, daemon=True) for s in (target, origin)]
    for t in threads:
        t.start()
    try:
        yield f'http://127.0.0.1:{origin.server_port}', hits
    finally:
        for s in (target, origin):
            s.shutdown(); s.server_close()
        for t in threads:
            t.join()


@pytest.mark.parametrize('status', [301, 302, 303, 307, 308])
def test_redirect_never_forwards_payload_or_credentials(status):
    with redirect_pair(status) as (url, hits):
        with pytest.raises(net.HTTPError):
            net.post(url, b'private draft', headers={'Authorization': CANARY})
        assert len(hits) == 1


def test_checker_does_not_follow_loopback_redirect(monkeypatch):
    from pp import safety_gate
    with redirect_pair(307) as (url, hits):
        monkeypatch.setenv('PP_SAFETY_GATE_URL', url)
        assert safety_gate.external_check('private draft')['status'] == 'error'
        assert len(hits) == 1


def test_anthropic_urllib_does_not_follow_redirect(monkeypatch):
    import urllib.request
    with redirect_pair(307) as (url, hits):
        original = urllib.request.Request
        monkeypatch.setattr(urllib.request, 'Request', lambda ignored, *a, **kw: original(url, *a, **kw))
        with pytest.raises(llm.LLMError):
            service._api_transport(service.Credentials(anthropic=CANARY))('react', 'sys', 'draft', 'fake', 3)
        assert len(hits) == 1


@pytest.mark.parametrize('provider,region,label', [('api', '', '서버 위치 확인 필요'),
    ('upstage', 'global', '서버 위치 확인 필요'), ('upstage', 'kr', '국내(Upstage)')])
def test_paid_quote_lists_actual_recipients(monkeypatch, provider, region, label):
    monkeypatch.setenv('PP_LLM_PROVIDER', 'cli')
    monkeypatch.setenv('PP_JEV_PROVIDER', provider)
    monkeypatch.setenv('PP_UPSTAGE_REGION', region)
    monkeypatch.setenv('UPSTAGE_API_KEY', 'fake-upstage')
    monkeypatch.setenv('TYPESAFE_API_KEY', 'fake-typesafe')
    quote = service.estimate('가상 접수 안내입니다.', credentials=service.Credentials(typesafe='fake-typesafe'))
    recipients = quote['recipients']
    assert any(r['provider'] == 'Anthropic' and r['label'] == '해외 서버 전송(Anthropic, 미국)' for r in recipients)
    assert any(label in r['label'] and r['stage'] == 'distribution' for r in recipients)
    assert any(r['stage'] == 'clarity' and r['optional'] for r in recipients)
    assert all(r['payload'] for r in recipients)


def test_lawmaking_and_public_notice_keep_fixed_legal_notice(monkeypatch):
    from pp import lawmaking, mcp_notices, public_rules
    monkeypatch.setattr(lawmaking, 'notice', lambda *a: dict(text='가상 법령 안내입니다.', source='test'))
    assert public_rules.LEGAL_NOTICE in json.dumps(mcp_notices.get_notice('12'), ensure_ascii=False)
    assert public_rules.LEGAL_NOTICE in json.dumps(lawmaking.parse_api_result('<r><retMsg>200</retMsg></r>'), ensure_ascii=False)
