"""Resolved transmission disclosures; DNS spelling is never evidence of a region."""
import ipaddress
from urllib.parse import urlparse

ANTHROPIC = '해외 서버 전송(Anthropic, 미국)'
UNKNOWN = '서버 위치 확인 필요'
# The documented provider-owned KR endpoint is the only verified domestic mapping.
VERIFIED_KOREAN = set()  # 2026-11-28: KR chat/decision unavailable with current key


def korean_region(url):
    try:
        parsed = urlparse(url)
        return (not parsed.username and not parsed.password and
                (parsed.scheme, (parsed.hostname or '').lower(), parsed.port or 443) in VERIFIED_KOREAN)
    except ValueError:
        return False


def local_address(url):
    try:
        host = (urlparse(url).hostname or '').lower()
        if host == 'localhost':
            return True
        address = ipaddress.ip_address(host)
        return address.is_loopback or any(address in ipaddress.ip_network(network) for network in (
            '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7'))
    except ValueError:
        return False


def _row(spec,stage,payload,optional=False):
    from . import providers
    selected=providers.resolve_config()
    training=('유료 프로젝트 사용자 확인: 비학습 정책 적용 여부는 계정에서 확인' if selected.google_billing=='paid' else
              '유료 프로젝트 미확인: 무료 등급은 학습·사람 검토 가능') if spec.provider=='google' else '일반 API 비학습 정책, 계정 약관·보관 조건 확인'
    if spec.provider=='upstage' and spec.role=='decision':
        training='API 입력은 모델 학습에 사용하지 않으며 서비스 제공에 필요한 경우 외에는 저장하지 않음(제공자 정책, 2026-11-28)'
    return dict(stage=stage,provider={'anthropic':'Anthropic','openai':'OpenAI','google':'Google','upstage':'Upstage','typesafe':'TypeSafe'}.get(spec.provider,spec.provider),
                label=spec.label,payload=payload,optional=optional,model=spec.model,role=spec.role,region=spec.region,
                training_policy=training,training_policy_source='https://console.upstage.ai/docs/models/solar-decide' if spec.provider=='upstage' and spec.role=='decision' else '',
                destination_policy_source='https://www.upstage.ai/privacy-policy' if spec.provider=='upstage' else '',contract_status=spec.readiness,probe_status=spec.probe_status,
                price_revision=spec.price.id+':'+spec.price.source_revision,token_bound_status=spec.token_bound.status)


def review(mock=False):
    from . import providers
    selected=providers.resolve_config({'PP_LLM_PROVIDER':'mock'}) if mock else providers.resolve_config()
    return [_row(selected.sentence,'review','외부 전송 없음' if mock else '가린 문안·줄 번호·관점 지시문')]


def law_check(mock=False):
    rows=[]
    for stage,payload in (('law_extract','가린 공고 문안·주장 추출 지시문'),('law_judge','가린 주장 한 건·받은 법령 원문·기계 대조·적용 기간')):
        row=review(mock)[0];row.update(stage=stage,payload='외부 전송 없음' if mock else payload);rows.append(row)
    rows.append(dict(stage='law_mcp',provider='mock' if mock else '국가법령정보센터',label='외부 전송 없음(0원 체험)' if mock else UNKNOWN,
                     payload='외부 전송 없음' if mock else '명시된 법령·조례명과 조문 번호·시행일·엔진 조립 인용만(공고 본문 전송 금지, 겹치는 제목·조회값은 결과에 바이트로 기록)',optional=False))
    return rows


def ask(credentials,decision):
    from . import providers,mcp_setup
    if mcp_setup.mock_mode():
        return [dict(stage='all',provider='mock',label='외부 전송 없음(0원 체험)',payload='외부 전송 없음',optional=False)]
    selected=providers.resolve_config()
    rows=[_row(selected.sentence,'reasons','가린 문안·이름을 뺀 합성 인물 설정·반응 수집과 정리 지시문')]
    if decision['available']:
        rows.append(_row(selected.decision,'distribution','가린 문안·이름을 뺀 합성 인물 설정·세 문항과 선택지',True))
    if credentials.typesafe:
        rows.append(_row(providers._model('typesafe','decision'),'clarity','가린 문안 조항·명료성 질문',True))
    return rows


def text(rows):
    stages = {'review': '검토', 'reasons': '반응 수집·정리', 'distribution': '분포 판단', 'clarity': '명료성 점검', 'all': '전체', 'law_extract': '법령 주장 추출', 'law_judge': '법령 근거 판단', 'law_mcp': '법령 원문 조회'}
    return '\n'.join(f"보내는 곳: {stages.get(r['stage'], r['stage'])} · {r['provider']} · {r['label']} · {r['payload']}" +
                     (' · 선택 사용' if r['optional'] else '') +
                     (' · ' + r['training_policy'] if r.get('provider')=='Upstage' and r.get('role')=='decision' else '') for r in rows)
