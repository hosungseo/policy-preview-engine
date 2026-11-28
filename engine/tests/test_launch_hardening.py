from planned_helpers import start_cli
"""Offline regressions for G02/G07/G08/G09/G10 at the public and legacy boundaries."""
import json
import traceback
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

from pp import budget, config, jev, llm, mcp_setup, net, service, providers
from planned_helpers import fake_provider_http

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
def test_legacy_llm_error_never_exports_provider_text(monkeypatch, adapter, paid_provider):
    monkeypatch.setenv('PP_LLM_PROVIDER', adapter if adapter in {'openai', 'exaone','cli'} else 'anthropic')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'fixture-key')
    if adapter in {'openai','exaone','cli'}:
        monkeypatch.setenv('PP_LLM_BASE_URL', 'https://fake.invalid/v1')
    if adapter in {'openai','exaone','cli'}:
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
    with pytest.raises((llm.LLMError,providers.ProviderError)) as caught:
        llm.complete_json('react', 'system', 'prompt', model=config.REACT_MODEL,
                          retries=0, validate=validate if adapter == 'validator' else None)
    assert CANARY not in formatted(caught.value)


def test_jev_whitelists_success_cache_and_numeric_usage(tmp_path, monkeypatch, paid_provider):
    monkeypatch.setenv('PP_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('PP_JEV_PROVIDER', 'api')
    monkeypatch.setenv('PP_JEV_CACHE', '1')
    monkeypatch.setenv('TYPESAFE_API_KEY', CANARY)
    fake_provider_http(monkeypatch, lambda *a, **kw: json.dumps(dict(
        headers={'authorization': CANARY}, debug=CANARY, model='jev-latest',
        answers={'q': dict(type='noul', noul=.5, debug=CANARY)},
        usage={'input_tokens': 10, 'output_tokens': 2, 'debug': CANARY})))
    out = jev.evaluate('state', {'q': {'type': 'noul', 'instructions': 'x'}}, retries=0)
    assert CANARY not in json.dumps(out)
    assert out['answers'] == {'q': {'type': 'noul', 'noul': .5}}
    assert not (tmp_path/'jev-cache.sqlite').exists()


def test_attempt_journal_stores_only_numeric_usage(tmp_path):
    path = tmp_path / 'budget.json'
    with budget.use_prices({'llm': (1, 5)}), budget.Budget(budget.Limits(max_cost_usd=1), path=path).scope() as ledger:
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
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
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


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_anthropic_urllib_does_not_follow_redirect(monkeypatch, status):
    import urllib.request
    with redirect_pair(status) as (url, hits):
        original = urllib.request.Request
        monkeypatch.setattr(urllib.request, 'Request', lambda ignored, *a, **kw: original(url, *a, **kw))
        with pytest.raises((llm.LLMError,__import__('pp.providers',fromlist=['ProviderError']).ProviderError)):
            service._api_transport(service.Credentials(anthropic=CANARY))('react', 'sys', 'draft', 'fake', 3)
        assert len(hits) == 0


@pytest.mark.parametrize('provider,region,label', [('api', '', '서버 위치 확인 필요'),
    ('upstage', 'global', '해외 전송'), ('upstage', 'kr', '한국 리전 주소(실측 전')])
def test_paid_quote_lists_actual_recipients(monkeypatch, provider, region, label):
    monkeypatch.setenv('PP_LLM_PROVIDER', 'anthropic')
    monkeypatch.setenv('PP_JEV_PROVIDER', provider)
    monkeypatch.setenv('PP_UPSTAGE_REGION', region)
    monkeypatch.setenv('UPSTAGE_API_KEY', 'fake-upstage')
    monkeypatch.setenv('TYPESAFE_API_KEY', 'fake-typesafe')
    if provider=='upstage' and region=='kr':
        from pp import providers
        with pytest.raises(providers.ProviderError,match='provider_region_unavailable'):
            service.estimate('가상 접수 안내입니다.', credentials=service.Credentials(typesafe='fake-typesafe',upstage='fake-upstage'))
        return
    quote = service.estimate('가상 접수 안내입니다.', credentials=service.Credentials(typesafe='fake-typesafe',upstage='fake-upstage'))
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


@pytest.mark.parametrize('path', ['survey', 'deep'])
def test_hosted_service_errors_keep_no_provider_detail_or_traceback(path, tmp_path, monkeypatch, caplog):
    from ppservice import deep, jobs
    from ppservice.db import Database
    from test_svc_survey import make_settings, new_user, new_survey, QUESTION, OPTIONS
    monkeypatch.setenv('PP_PERSONA_SOURCE', 'bundle')
    monkeypatch.setenv('PP_SEMANTIC', 'off')
    settings = make_settings(tmp_path, monkeypatch)
    db = Database(settings.db_path)
    uid = new_user(db)
    sid = new_survey(db, uid)
    submitted, _ = jobs.submit(db, settings, uid, sid, QUESTION, OPTIONS)
    run_id = submitted['id']
    def fail(*a, **kw):
        raise llm.LLMError(CANARY)
    monkeypatch.setattr(jobs.panel, 'load', fail)
    if path == 'survey':
        runner = jobs.JobRunner(db, settings, evaluate=lambda *a: None)
        claimed = runner._claim()
        assert claimed
        runner.run_one(*claimed)
        row = db.one('SELECT error_detail FROM runs WHERE id=?', (run_id,))
    else:
        with db.tx() as con:
            con.execute("UPDATE runs SET status='succeeded' WHERE id=?", (run_id,))
        deep.request(db, settings, uid, run_id)
        claim = deep.claim(db)
        deep.run_one(db, settings, *claim)
        row = db.one('SELECT error_detail FROM deeps WHERE run_id=?', (run_id,))
    assert row['error_detail'] and CANARY not in row['error_detail']
    assert CANARY not in caplog.text
    assert 'Traceback' not in caplog.text


def test_legacy_failures_are_codes_even_if_an_injected_model_raises_secret(tmp_path, monkeypatch):
    from pp import react
    monkeypatch.setenv('PP_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('PP_LLM_PROVIDER', 'mock')
    def fail(*a, **kw):
        raise llm.LLMError(CANARY)
    monkeypatch.setattr(llm, 'complete_json', fail)
    from test_jev import PERSON
    _, failures = react.run_reactions([PERSON], '가상 문안', tmp_path / 'reactions.jsonl')
    assert failures == [{'uuid': 'u1', 'error': 'model_call_failed'}]


def test_public_errors_and_cli_preview_do_not_echo_provider_body(monkeypatch, tmp_path, capsys):
    from pp import cli, mcp
    from pp.jobs import Jobs
    from pp.mcp_setup import error_payload
    monkeypatch.setenv('PP_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('PP_LLM_PROVIDER', 'anthropic')
    monkeypatch.delenv('PP_JEV_PROVIDER', raising=False)
    monkeypatch.delenv('TYPESAFE_API_KEY', raising=False)
    error = error_payload(jev.JevError(CANARY))
    assert CANARY not in str(error)
    rendered = mcp.tool_result(error, error=True)
    assert CANARY not in str(rendered)
    policy = tmp_path / 'policy.md'
    policy.write_text('가상 접수 안내입니다.')
    def fail(*a, **kw):
        raise jev.JevError(CANARY)
    monkeypatch.setattr(service, 'run_policy', fail)
    assert start_cli(['run', str(policy), '--sample', '1']) == 2
    captured = capsys.readouterr()
    assert CANARY not in captured.err + captured.out
    assert '해외 서버 전송(Anthropic, 미국)' in captured.err
    assert 'recipients' in captured.err


def test_successful_anthropic_text_redacts_request_local_credentials(monkeypatch):
    from io import StringIO
    key = 'request-local-fictional-canary'
    monkeypatch.setattr(service, '_anthropic_open', lambda *a, **kw: StringIO(json.dumps({
        'stop_reason':'end_turn', 'content': [{'type': 'text', 'text': json.dumps({'reason': key})}],
        'usage': {'input_tokens': 1, 'output_tokens': 1, 'headers': key}})))
    text = service._api_transport(service.Credentials(anthropic=key))('react', 's', 'p', 'm', 1)
    assert key not in text and '비밀값 숨김' in text


def test_unknown_transport_llm_error_is_not_trusted(monkeypatch, paid_provider):
    monkeypatch.setenv('PP_LLM_PROVIDER', 'anthropic')
    monkeypatch.setattr(llm.time, 'sleep', lambda *a: None)
    def fail(*a):
        raise llm.LLMError(CANARY)
    monkeypatch.setattr(llm, '_call', fail)
    with pytest.raises((llm.LLMError,providers.ProviderError)) as caught:
        llm.complete_json('react', 's', 'p', model=config.REACT_MODEL, retries=0)
    assert CANARY not in formatted(caught.value)


def test_legal_notice_survives_bounded_cards_and_legacy_export(tmp_path, monkeypatch):
    from pp import archived_examples, summary_card, export, public_rules
    result = archived_examples.load('life-safety-decree')
    assert public_rules.LEGAL_NOTICE in summary_card.build(result, 'example')['text']


def test_resolved_recipient_change_requires_new_consent(tmp_path, monkeypatch):
    from pp.jobs import Jobs
    monkeypatch.setenv('PP_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('PP_LLM_PROVIDER', 'anthropic')
    monkeypatch.setenv('PP_JEV_PROVIDER', 'upstage')
    monkeypatch.setenv('UPSTAGE_API_KEY', 'fake-only')
    monkeypatch.setenv('PP_UPSTAGE_REGION', 'global')
    jobs = Jobs()
    try:
        plan = jobs.estimate('가상 접수 안내입니다.')
        monkeypatch.setenv('PP_UPSTAGE_REGION', 'kr')
        with pytest.raises(service.RequestError):
            jobs.start_planned(plan_id=plan['plan_id'])
    finally:
        jobs.close()
