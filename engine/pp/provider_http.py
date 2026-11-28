"""Provider-only HTTP/1.1: fixed origin, pinned DNS, fresh auth, no proxies or redirects."""
import http.client
import io
import json
import socket
import ssl
from urllib.parse import urlsplit
from . import llm, net, providers

MAX_RESPONSE_BYTES=1048576


def validate_url(url, *, local=False):
    try:
        p=urlsplit(url)
        if local:
            providers.local_origin(url)
        elif (p.scheme!='https' or p.port not in (None,443) or p.username or p.password or p.query or p.fragment or
              (p.hostname,p.path) not in {
                  ('api.anthropic.com','/v1/messages'), ('api.openai.com','/v1/chat/completions'),
                  ('api.openai.com','/v1/decisions'), ('generativelanguage.googleapis.com','/v1beta/decisions'),
                  ('generativelanguage.googleapis.com','/v1beta/models/gemini-3.5-flash-lite:generateContent'),
                  ('api.upstage.ai','/v1/chat/completions'), ('kr.api.upstage.ai','/v1/chat/completions'),
                  ('api.upstage.ai','/v1/systemone'), ('kr.api.upstage.ai','/v1/systemone'),
                  ('api.typesafe.ai','/v1/systemone')}):
            raise ValueError()
        return p
    except (TypeError,ValueError):
        raise providers.ProviderError('unsupported_endpoint') from None


def resolved_addresses(host,port,local):
    import ipaddress
    try:
        addresses=socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)
        if not addresses:
            raise ValueError()
        for family,kind,proto,_,address in addresses:
            ip=ipaddress.ip_address(address[0])
            if not (ip.is_loopback if local else ip.is_global):
                raise ValueError()
        return addresses
    except (OSError,ValueError):
        raise providers.ProviderError('unsupported_endpoint') from None


def connect_socket(host,port,timeout,*,tls,local):
    addresses=resolved_addresses(host,port,local)
    for family,kind,proto,_,address in addresses:
        sock=socket.socket(family,kind,proto)
        try:
            sock.settimeout(timeout)
            sock.connect(address)  # the validated sockaddr, never a second DNS lookup
            return ssl.create_default_context().wrap_socket(sock,server_hostname=host) if tls else sock
        except (OSError,ValueError):
            sock.close()
    raise llm.LLMError('provider_connection_failed')


def connection(url,timeout,*,local=False):
    p=validate_url(url,local=local)
    conn=http.client.HTTPConnection(p.hostname,p.port or (443 if p.scheme=='https' else 80),timeout=timeout)
    def connect():
        conn.sock=connect_socket(p.hostname,conn.port,timeout,tls=p.scheme=='https',local=local)
    conn.connect=connect
    return conn


def _request(url,body,headers,timeout,*,local=False):
    p=validate_url(url,local=local)
    conn=connection(url,timeout,local=local)
    try:
        conn.request('POST',p.path,body=body,headers=headers)
        response=conn.getresponse()
        data=response.read(MAX_RESPONSE_BYTES+1 if response.status<300 else 200)
        if response.status>=300:
            safe=net.HTTPError(response.status,dict(response.getheaders()),data)
            code='model_opt_in_required' if response.status==403 and safe.error_code=='model_opt_in_required' else f'provider_http_{response.status}'
            raise llm.LLMError(code)
        if len(data)>MAX_RESPONSE_BYTES:
            raise llm.LLMError('provider_response_invalid')
        return data
    except (llm.LLMError,providers.ProviderError):
        raise
    except Exception:
        raise llm.LLMError('provider_connection_failed') from None
    finally:
        conn.close()


def urlopen(request,*,timeout):
    """Compatibility hook for the Anthropic urllib request, with the same pinned connector."""
    if request.full_url != 'https://api.anthropic.com/v1/messages':
        raise providers.ProviderError('unsupported_endpoint')
    return io.BytesIO(_request(request.full_url,request.data,dict(request.header_items()),timeout))


def send(request,key,*,timeout,anthropic_open=None):
    spec=request.spec
    spec.require_contract()
    url=spec.origin+spec.path
    canonical=providers._model(spec.provider,spec.role,spec.model,spec.region or 'global',url if spec.provider=='local' else '')
    canonical.require_contract()
    if (canonical.origin,canonical.path)!=(spec.origin,spec.path):
        raise providers.ProviderError('unsupported_endpoint')
    validate_url(url,local=spec.provider=='local')
    headers={'content-type':'application/json'}
    if spec.provider=='anthropic':
        headers.update({'x-api-key':key,'anthropic-version':'2023-06-01'})
    elif spec.provider=='google':
        headers['x-goog-api-key']=key
    elif key:
        headers['authorization']='Bearer '+key
    try:
        if spec.provider=='anthropic' and anthropic_open is not None:
            import urllib.request
            with anthropic_open(urllib.request.Request(url,data=request.body,headers=headers),timeout=timeout) as response:
                data=response.read()
                if len(data)>MAX_RESPONSE_BYTES:
                    raise llm.LLMError('provider_response_invalid')
        else:
            data=_request(url,request.body,headers,timeout,local=spec.provider=='local')
    except llm.LLMError as exc:
        if str(exc) in {'provider_http_401','provider_http_403'}:
            suffix='_authentication_failed' if str(exc).endswith('401') else '_permission_required'
            raise providers.ProviderError(spec.provider+suffix) from None
        raise
    try:
        result=json.loads(data)
        if not isinstance(result,dict):
            raise ValueError()
        return result
    except (ValueError,TypeError):
        raise llm.LLMError('provider_response_invalid') from None
