"""No redirect, proxy inheritance, credential fallback or DNS rebinding."""
import json
import socket
import pytest
from pp import providers, service, llm, budget
from pp import provider_http
from pp.provider_adapters import sentence


@pytest.mark.parametrize('url', ['https://api.openai.com.evil/v1/chat/completions',
    'https://api.openai.com:444/v1/chat/completions', 'https://key@api.openai.com/v1/chat/completions',
    'http://api.openai.com/v1/chat/completions', 'https://api.openai.com/v1/chat/completions?key=foo',
    'https://api.openai.com/v1/chat/completions#key', 'https://127.0.0.1/v1/chat/completions',
    'https://api.openai.com/v1/responses', 'https://api.openai.com/v1/chat/completions/'])
def test_exact_origin_and_path(url):
    with pytest.raises(providers.ProviderError):
        provider_http.validate_url(url)


@pytest.mark.parametrize('address', ['127.0.0.1','10.0.0.1','169.254.169.254','::1','fe80::1','192.168.1.1'])
def test_hosted_private_dns_rejected(monkeypatch,address):
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,6,'',(address,443))])
    with pytest.raises(providers.ProviderError,match='unsupported_endpoint'):
        provider_http.resolved_addresses('api.openai.com',443,False)


def test_connect_uses_validated_ip_and_original_tls_hostname(monkeypatch):
    events=[]
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('8.8.8.8',443))])
    class Sock:
        def __init__(self,*a): pass
        def settimeout(self,t): pass
        def connect(self,target): events.append(target)
        def close(self): pass
    class TLS:
        def wrap_socket(self,sock,server_hostname):
            events.append(server_hostname)
            return sock
    monkeypatch.setattr(socket,'socket',Sock)
    monkeypatch.setattr(provider_http.ssl,'create_default_context',lambda:TLS())
    provider_http.connect_socket('api.openai.com',443,5,tls=True,local=False)
    assert events==[('8.8.8.8',443),'api.openai.com']


def test_request_credentials_never_fall_back_to_other_vendors(monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY','env-anthropic-canary')
    creds=service.Credentials('request-anthropic-canary','request-typesafe-canary',openai='request-openai-canary')
    assert creds.key_for('google')==''
    assert creds.key_for('openai')=='request-openai-canary'
    assert 'canary' not in repr(creds)


def test_redirect_and_error_body_never_escape(monkeypatch):
    seen=[]
    class Response:
        status=307
        def read(self,n): return b'Authorization: request-openai-canary'
        def getheaders(self): return [('Location','https://evil.example')]
    class Connection:
        def request(self,*a,**kw): seen.append((a,kw))
        def getresponse(self): return Response()
        def close(self): pass
    monkeypatch.setattr(provider_http,'connection',lambda *a,**kw:Connection())
    req=sentence.prepare(providers.resolve_config({'PP_SENTENCE_PROVIDER':'openai'}).sentence,'react','s','p')
    with pytest.raises(llm.LLMError,match='provider_http_307') as exc:
        provider_http.send(req,'request-openai-canary',timeout=2)
    assert len(seen)==1
    assert 'canary' not in str(exc.value)


def test_usage_unknown_does_not_become_free():
    _, usage, _, _=sentence.parse('google', {'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{}'}]}}]})
    assert not usage


@pytest.mark.parametrize('vendor',['anthropic','openai','google','upstage','typesafe','local'])
@pytest.mark.parametrize('status',[401,403])
def test_provider_auth_errors_are_actionable_without_body(monkeypatch,vendor,status):
    from pp import mcp_setup
    from pp.provider_adapters import native_decision
    env={'PP_SENTENCE_PROVIDER':vendor} if vendor in {'anthropic','openai','google','upstage'} else {'PP_DECISION_PROVIDER':vendor}
    if vendor=='local': env['PP_JEV_URL']='http://127.0.0.1:9911/v1/systemone'
    config=providers.resolve_config(env)
    req=sentence.prepare(config.sentence,'react','s','p') if vendor in {'anthropic','openai','google','upstage'} else native_decision.prepare(config.decision,{}, {})
    def fail(*a,**kw): raise llm.LLMError('provider_http_'+str(status))
    monkeypatch.setattr(provider_http,'_request',fail)
    with pytest.raises(providers.ProviderError) as caught:
        provider_http.send(req,'request-key-canary',timeout=1)
    error=mcp_setup.error_payload(caught.value)
    assert error['code']==vendor+('_authentication_failed' if status==401 else '_permission_required')
    assert 'canary' not in str(error)
    if vendor=='local': assert 'PP_JEV_API_KEY' in error['next_action']


def test_provider_identity_cannot_send_auth_to_another_allowed_origin(monkeypatch):
    from dataclasses import replace
    spec=providers.resolve_config({'PP_SENTENCE_PROVIDER':'openai'}).sentence
    crossed=replace(spec,origin='https://api.anthropic.com',path='/v1/messages')
    request=sentence.prepare(crossed,'react','s','p')
    monkeypatch.setattr(provider_http,'connection',lambda *a,**kw:pytest.fail('cross-origin auth forbidden'))
    with pytest.raises(providers.ProviderError,match='unsupported_endpoint'):
        provider_http.send(request,'request-key-canary',timeout=1)


def test_pending_native_adapter_cannot_be_promoted_by_a_local_request(monkeypatch):
    from dataclasses import replace
    spec=providers.resolve_config({'PP_DECISION_PROVIDER':'openai'}).decision
    spec=replace(spec,readiness='verified')
    request=providers.PreparedRequest(spec,'decision',b'{}',0,1024,'')
    monkeypatch.setattr(provider_http,'connection',lambda *a,**k:pytest.fail('pending contract cannot dispatch'))
    with pytest.raises(providers.ProviderError,match='provider_contract_pending'):
        provider_http.send(request,'fixture-key',timeout=1)
