"""Immutable public BYOK registry. Resolving a configuration never opens a connection."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from decimal import Decimal
import hashlib
import ipaddress
import json
import os
from urllib.parse import urlsplit
from .mcp_setup import SetupError

REVISION = 'byok/1/2026-11-28'
BOUND_REVISION = 'bytes/1/2026-11-28'
_snapshot = ContextVar('pp_provider_config', default=None)


class ProviderError(SetupError):
    """Only fixed engine codes, never environment values or remote error text."""
    def __str__(self):
        return self.code


@dataclass(frozen=True)
class PriceSpec:
    id: str
    input: str
    output: str
    long_input: str = ''
    long_output: str = ''
    source_revision: str = REVISION
    valid_from: str = '2026-11-28'
    valid_until: str = ''
    currency: str = 'USD'
    tax_policy: str = 'KRW conversion includes margin; no second VAT multiplier'

    def rates(self, tokens=0):
        high = self.long_input and tokens > 100000
        return (Decimal(self.long_input if high else self.input),
                Decimal(self.long_output if high else self.output))


@dataclass(frozen=True)
class TokenBoundSpec:
    id: str
    factor: str
    status: str

    def bound(self, body):
        size = len(body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode())
        return int(((Decimal(size) + 1024) * Decimal(self.factor)).to_integral_value(rounding='ROUND_CEILING'))


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    allowed_origins: tuple[str, ...]
    auth_env: str
    sentence_models: tuple[str, ...]
    decision_models: tuple[str, ...]


@dataclass(frozen=True)
class ModelSpec:
    provider: str
    role: str
    model: str
    origin: str
    path: str
    key_env: str
    price: PriceSpec
    token_bound: TokenBoundSpec
    readiness: str
    label: str
    region: str = ''
    measurement_kind: str = ''
    contract_version: str = REVISION
    probe_status: str = '실측 전(검증 안 됨)'

    def require_contract(self):
        if self.readiness == 'unavailable':
            raise ProviderError('provider_region_unavailable')
        if self.readiness == 'contract_pending':
            raise ProviderError('provider_contract_pending')


@dataclass(frozen=True)
class ResolvedConfig:
    sentence: ModelSpec
    decision: ModelSpec
    mode: str
    optional_clarity: bool
    google_billing: str
    upstage_region: str
    decision_explicit: bool = False

    @property
    def fingerprint(self):
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


PROVIDERS = (
    ProviderSpec('anthropic', ('https://api.anthropic.com',), 'ANTHROPIC_API_KEY',
                 ('claude-haiku-5-5', 'claude-haiku-4-5-20251001'), ()),
    ProviderSpec('openai', ('https://api.openai.com',), 'OPENAI_API_KEY', ('gpt-6-luna',), ('gpt-6-luna',)),
    ProviderSpec('google', ('https://generativelanguage.googleapis.com',), 'GEMINI_API_KEY',
                 ('gemini-3.5-flash-lite',), ('gemini-decision-1',)),
    ProviderSpec('upstage', ('https://api.upstage.ai', 'https://kr.api.upstage.ai'), 'UPSTAGE_API_KEY',
                 ('solar-mini-4', 'solar-mini-4-260922'), ('solar-decide', 'solar-decide-flash')),
    ProviderSpec('typesafe', ('https://api.typesafe.ai',), 'TYPESAFE_API_KEY', (), ('jev-latest',)),
    ProviderSpec('local', (), 'PP_JEV_API_KEY', (), ('tev1:4b',)),
)
# Standard prices only: no promotional, opt-in, cache or batch discounts.
PRICES = {
    'claude-haiku-5-5': PriceSpec('haiku55', '.10', '.50', '.50', '2.50'),
    'claude-haiku-4-5-20251001': PriceSpec('haiku45', '1', '5'),
    'gpt-6-luna:sentence': PriceSpec('luna-chat', '.10', '.50'),
    'gemini-3.5-flash-lite': PriceSpec('flash-lite', '.30', '2.50'),
    'solar-mini-4': PriceSpec('solar-mini', '.10', '.40'),
    'decision': PriceSpec('native-decision', '.10', '0'),
    'jev-latest': PriceSpec('jev', '.042', '0'),
    'free': PriceSpec('free', '0', '0'),
}


def local_origin(url):
    try:
        p = urlsplit(url)
        host = p.hostname
        if p.scheme not in {'http', 'https'} or p.username or p.password or p.query or p.fragment:
            raise ValueError()
        if host != 'localhost' and not ipaddress.ip_address(host).is_loopback:
            raise ValueError()
        port = p.port
        if port is not None and not 1 <= port <= 65535:
            raise ValueError()
        if p.path != '/v1/systemone':
            raise ValueError()
        return p.scheme + '://' + p.netloc
    except (ValueError, TypeError):
        raise ProviderError('unsupported_endpoint') from None


def contract_files():
    from importlib.resources import files
    return files('pp')


def verify_contracts():
    try:
        root=contract_files()
        pin=json.loads(root.joinpath('provider_contract_pin.json').read_text())
        for name,digest in pin.items():
            if name not in {'native-decisions-pending.json','sentence-requests.json'}:
                raise ValueError()
            raw=root.joinpath('data/provider_contracts',name).read_bytes()
            if hashlib.sha256(raw).hexdigest()!=digest:
                raise ValueError()
        if set(pin)!={'native-decisions-pending.json','sentence-requests.json'}:
            raise ValueError()
        return hashlib.sha256(json.dumps(pin,sort_keys=True).encode()).hexdigest()
    except (OSError,ValueError,TypeError,AttributeError):
        raise ProviderError('provider_contract_drift') from None


def _model(provider, role, model='', region='global', local_url=''):
    if provider in {'mock', 'none'}:
        if role == 'sentence' and provider == 'none':
            raise ProviderError('unsupported_provider')
        return ModelSpec(provider, role, provider, '', '', '', PRICES['free'],
                         TokenBoundSpec(BOUND_REVISION, '1', 'free'), 'verified',
                         '외부 전송 없음(0원 체험)' if provider == 'mock' else '판단 사용 안 함',
                         measurement_kind='one_hot' if provider == 'mock' else '', probe_status='해당 없음')
    spec = next((p for p in PROVIDERS if p.id == provider), None)
    if spec is None:
        raise ProviderError('unsupported_provider')
    allowed = spec.sentence_models if role == 'sentence' else spec.decision_models
    model = model or (allowed[0] if allowed else '')
    if model not in allowed:
        raise ProviderError('unsupported_model')
    origin = local_origin(local_url) if provider == 'local' else spec.allowed_origins[-1 if provider == 'upstage' and region == 'kr' else 0]
    price_key = ('gpt-6-luna:sentence' if provider == 'openai' and role == 'sentence' else
                 'decision' if role == 'decision' and provider in {'openai', 'google', 'upstage'} else
                 'solar-mini-4' if model.startswith('solar-mini-4') else
                 'free' if provider == 'local' else model)
    paths = {'anthropic': '/v1/messages', 'typesafe': '/v1/systemone', 'local': '/v1/systemone',
             'upstage': '/v1/chat/completions' if role == 'sentence' else '/v1/systemone',
             'openai': '/v1/chat/completions' if role == 'sentence' else '/v1/decisions',
             'google': '/v1beta/models/gemini-3.5-flash-lite:generateContent' if role == 'sentence' else '/v1beta/decisions'}
    labels = {'anthropic': '해외 서버 전송(Anthropic, 미국)', 'openai': '해외 서버 전송(OpenAI)',
              'google': '해외 서버 전송(Google)', 'typesafe': 'TypeSafe(서버 위치 확인 필요)',
              'local': '로컬 주소(기관 내부 처리 여부는 설치 담당자 확인)',
              'upstage': 'Upstage KR: Closed Beta, 승인 필요(현재 키 미승인, 2026-11-28)' if region == 'kr' else '해외 전송(업스테이지 글로벌, 미국 AWS 위탁 가능)'}
    pending = role == 'decision' and provider in {'openai', 'google'}
    unavailable=provider=='upstage' and region=='kr'
    probed=provider=='upstage' and region=='global' and model=='solar-decide'
    legacy = provider in {'anthropic', 'typesafe', 'local'}
    return ModelSpec(provider, role, model, origin, paths[provider], spec.auth_env, PRICES[price_key],
                     TokenBoundSpec(BOUND_REVISION, '1' if legacy else '1.5', 'grandfathered assumption' if legacy else 'assumption, probe pending'),
                     'unavailable' if unavailable else 'contract_pending' if pending else 'verified' if provider == 'anthropic' or probed else 'probe_pending',
                     labels[provider], region if provider == 'upstage' else '',
                     'native_distribution' if role == 'decision' else '',
                     contract_version=REVISION+':'+verify_contracts(),
                     probe_status='Closed Beta, 승인 필요(현재 키 미승인, 2026-11-28)' if unavailable else 'probe-verified (2026-11-28)' if probed else '검증 미완료(2026-11-28: 이유 통과, 검토 HTTP 400)' if provider == 'anthropic' and model=='claude-haiku-5-5' else '실측 전(검증 안 됨)')


def resolve_config(env=None):
    if env is None and _snapshot.get() is not None:
        return _snapshot.get()
    env = os.environ if env is None else env
    def get(name, default=''):
        return (env.get(name) or default).strip()
    if get('PP_LLM_PROVIDER').lower() == 'mock':
        return ResolvedConfig(_model('mock', 'sentence'), _model('mock', 'decision'), 'mock', False, '', '')
    if get('PP_LLM_PROVIDER').lower() not in {'', 'anthropic', 'api'}:
        raise ProviderError('unsupported_provider')
    if any(get(k) for k in ('PP_LLM_BASE_URL', 'PP_LLM_API_KEY')):
        raise ProviderError('unsupported_endpoint')
    region = get('PP_UPSTAGE_REGION', 'global')
    base = get('UPSTAGE_BASE_URL').rstrip('/')
    if base:
        mapped = {'https://api.upstage.ai/v1': 'global', 'https://kr.api.upstage.ai/v1': 'kr'}.get(base)
        if not mapped:
            raise ProviderError('unsupported_endpoint')
        if get('PP_UPSTAGE_REGION') and region != mapped:
            raise ProviderError('provider_config_conflict')
        region = mapped
    if region not in {'global', 'kr'}:
        raise ProviderError('unsupported_endpoint')
    if get('PP_GOOGLE_BILLING_TIER','unverified') not in {'paid','unverified'}:
        raise ProviderError('provider_config_conflict')
    sentence = get('PP_SENTENCE_PROVIDER', 'anthropic')
    old_model = get('PP_REACT_MODEL') or get('PP_SYNTH_MODEL')
    old_model = 'claude-haiku-5-5' if old_model == 'haiku' else old_model
    if get('PP_REACT_MODEL') and get('PP_SYNTH_MODEL') and get('PP_REACT_MODEL') != get('PP_SYNTH_MODEL'):
        raise ProviderError('provider_config_conflict')
    new_model = get('PP_SENTENCE_MODEL')
    if old_model and ((new_model and old_model != new_model) or sentence != 'anthropic'):
        raise ProviderError('provider_config_conflict')
    old_decision = get('PP_JEV_PROVIDER')
    if old_decision == 'api':
        old_decision = 'local' if get('PP_JEV_URL') else 'typesafe'
    if not old_decision and get('PP_JEV_URL'):
        old_decision = 'local'
    decision = get('PP_DECISION_PROVIDER') or old_decision or 'upstage'
    if old_decision and get('PP_DECISION_PROVIDER') and old_decision != decision:
        raise ProviderError('provider_config_conflict')
    old_decision_model, new_decision_model = get('PP_JEV_MODEL'), get('PP_DECISION_MODEL')
    if old_decision_model and new_decision_model and old_decision_model != new_decision_model:
        raise ProviderError('provider_config_conflict')
    return ResolvedConfig(_model(sentence, 'sentence', new_model or old_model, region),
                          _model(decision, 'decision', new_decision_model or old_decision_model, region, get('PP_JEV_URL')),
                          'real', bool(get('TYPESAFE_API_KEY')), get('PP_GOOGLE_BILLING_TIER', 'unverified'), region,
                          bool(get('PP_DECISION_PROVIDER') or old_decision or new_decision_model or old_decision_model))


@contextmanager
def use_config(config=None):
    token = _snapshot.set(config or resolve_config())
    try:
        yield _snapshot.get()
    finally:
        _snapshot.reset(token)


@dataclass(frozen=True)
class PreparedRequest:
    spec: ModelSpec
    task: str
    body: bytes = field(repr=False)
    output_cap: int
    input_bound: int
    schema_hash: str
    adapter_version: str = REVISION

    @property
    def reservation(self):
        inp, out = self.spec.price.rates(self.input_bound)
        return float((Decimal(self.input_bound)*inp + Decimal(self.output_cap)*out)/1000000)

    @property
    def rates(self):
        return tuple(map(float, self.spec.price.rates(self.input_bound)))

    def actual_cost(self, inp, out):
        rates = self.spec.price.rates(inp)
        return float((Decimal(inp)*rates[0]+Decimal(out)*rates[1])/1000000)

    @property
    def cache_key(self):
        header=json.dumps(asdict(self.spec),sort_keys=True).encode()
        return hashlib.sha256(header+b'\0'+self.adapter_version.encode()+b'\0'+self.schema_hash.encode()+b'\0'+self.body).hexdigest()

    def receipt(self):
        return dict(provider=self.spec.provider, role=self.spec.role, model=self.spec.model,
                    price_revision=self.spec.price.id+':'+self.spec.price.source_revision,
                    price_snapshot=asdict(self.spec.price), contract_version=self.spec.contract_version,
                    token_bound_version=self.spec.token_bound.id, token_bound_status=self.spec.token_bound.status,
                    reserved_input=self.input_bound, reserved_output=self.output_cap,
                    adapter_version=self.adapter_version, schema_hash=self.schema_hash,
                    region=self.spec.region, measurement_kind=self.spec.measurement_kind,
                    probe_status=self.spec.probe_status)


def role_status(spec,credentials=None):
    present=(bool(credentials.key_for(spec.provider).strip()) if credentials is not None else
             bool(os.environ.get(spec.key_env,'').strip()) if spec.key_env else False)
    no_key=spec.provider in {'mock','none','local'}
    issues=[]
    if spec.readiness=='unavailable':
        issues.append('provider_region_unavailable')
    if spec.readiness=='contract_pending':
        issues.append('provider_contract_pending')
    if not no_key and not present:
        issues.append('missing_model_key' if spec.provider=='anthropic' else 'missing_'+spec.provider+'_key')
    return dict(provider=spec.provider,model=spec.model,destination=spec.label,region=spec.region,
                key_env=spec.key_env,key_present=present,key_valid='unknown',configuration_ready=not issues,
                contract_status=spec.readiness,probe_status=spec.probe_status,measurement_kind=spec.measurement_kind,
                token_bound_status=spec.token_bound.status,issues=issues)


def frozen_config(fn):
    """Freeze a boundary once, including its queued and nested worker threads."""
    from functools import wraps
    @wraps(fn)
    def wrapped(*args,**kwargs):
        from . import mcp_setup
        selected=resolve_config({'PP_LLM_PROVIDER':'mock'}) if mcp_setup.mock_mode() else resolve_config()
        with use_config(selected):
            return fn(*args,**kwargs)
    return wrapped
