"""Small HTTP helpers on httpx, shared by the model clients, the notice adapter and the data scripts.

Only http(s) URLs are accepted. Errors come back as two kinds the callers already distinguish: HTTPError for an
answer with an error status (with a local code and numeric retry headers only) and NetError for no answer at all.
"""
from __future__ import annotations

import httpx
import math
import urllib.request

UA = {"User-Agent": "Mozilla/5.0"}


class NetError(Exception):
    """No usable answer: connection refused, DNS failure, timeout."""


class HTTPError(Exception):
    def __init__(self, code: int, headers: dict, body: bytes):
        super().__init__(f"HTTP {code}")
        self.code = code
        self.headers = {}
        for name, value in headers.items():
            if name.lower() in {'retry-after', 'x-upstage-ratelimit-reset-tokens', 'x-upstage-ratelimit-reset-requests'}:
                try:
                    if math.isfinite(float(value)):
                        self.headers[name.lower()] = str(float(value))
                except (ValueError, TypeError):
                    pass
        # Preserve only the documented actionable opt-in code, never the remote body.
        self.body = b'model_opt_in_required' if b'model_opt_in_required' in (body or b'') else b''
        self.error_code = 'model_opt_in_required' if self.body else 'provider_http_error'


def _send(method: str, url: str, **kw) -> bytes:
    if not url.startswith(("https://", "http://")):
        raise NetError("unsupported_url")
    try:
        resp = httpx.request(method, url, follow_redirects=False, trust_env=False, **kw)
    except (httpx.HTTPError, ValueError):
        raise NetError("provider_connection_failed") from None
    if resp.status_code >= 300:
        raise HTTPError(resp.status_code, {k.lower(): v for k, v in resp.headers.items()}, resp.content[:200])
    return resp.content


def get(url: str, *, params: dict | None = None, headers: dict | None = None, timeout: float = 60) -> bytes:
    return _send("GET", url, params=params, headers=headers or UA, timeout=timeout)


def post(url: str, body: bytes, *, headers: dict, timeout: float = 60) -> bytes:
    return _send("POST", url, content=body, headers=headers, timeout=timeout)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def urlopen(request, *, timeout):
    """Anthropic's stdlib transport uses the same no-redirect policy as httpx."""
    return urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout)


def public_mcp_client(timeout=60):
    """SDK transport with the shared redirect policy and no inherited credentials/proxies."""
    return httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=timeout,
                             headers={'User-Agent': 'policy-preview-engine'})
