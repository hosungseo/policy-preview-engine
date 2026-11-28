"""Resolved transmission disclosures; DNS spelling is never evidence of a region."""
import ipaddress
from urllib.parse import urlparse

ANTHROPIC = '해외 서버 전송(Anthropic, 미국)'
UNKNOWN = '서버 위치 확인 필요'
# The documented provider-owned KR endpoint is the only verified domestic mapping.
VERIFIED_KOREAN = {('https', 'kr.api.upstage.ai', 443)}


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


def review(mock=False):
    return [dict(stage='review', provider='mock' if mock else 'Anthropic',
                 label='외부 전송 없음(0원 체험)' if mock else ANTHROPIC,
                 payload='외부 전송 없음' if mock else '가린 문안·줄 번호·관점 지시문', optional=False)]


def law_check(mock=False):
    return [dict(stage=stage, provider='mock' if mock else provider,
                 label='외부 전송 없음(0원 체험)' if mock else label,
                 payload='외부 전송 없음' if mock else payload, optional=False)
            for stage, provider, label, payload in (
                ('law_extract', 'Anthropic', ANTHROPIC, '가린 공고 문안·주장 추출 지시문'),
                ('law_judge', 'Anthropic', ANTHROPIC, '가린 주장 한 건·받은 법령 원문·기계 대조·적용 기간'),
                ('law_mcp', '국가법령정보센터', UNKNOWN, '명시된 법령·조례명과 조문 번호·시행일·엔진 조립 인용만(공고 본문 전송 금지, 겹치는 제목·조회값은 결과에 바이트로 기록)'))]


def ask(credentials, decision):
    from . import jev, mcp_setup
    if mcp_setup.mock_mode():
        return [dict(stage='all', provider='mock', label='외부 전송 없음(0원 체험)', payload='외부 전송 없음', optional=False)]
    rows = [dict(stage='reasons', provider='Anthropic', label=ANTHROPIC,
                 payload='가린 문안·합성 인물 설정·반응 수집과 정리 지시문', optional=False)]
    if decision['available']:
        with jev.ask_transport(credentials):
            provider, custom, url = jev.provider(), jev.custom_endpoint(), jev.api_url()
        name = 'Upstage' if provider == 'upstage' else '사용자 지정 판단 모델' if custom else 'TypeSafe'
        label = ('국내(Upstage)' if provider == 'upstage' and jev.upstage_is_korean_region() else
                 '로컬 주소(기관 내부 처리 여부는 설치 담당자 확인)' if custom and local_address(url) else UNKNOWN)
        rows.append(dict(stage='distribution', provider=name, label=label,
                         payload='가린 문안·합성 인물 설정·판단 질문과 선택지', optional=True))
    if credentials.typesafe:
        mock = jev.provider() == 'mock'
        rows.append(dict(stage='clarity', provider='mock' if mock else 'TypeSafe',
                         label='외부 전송 없음(0원 체험)' if mock else UNKNOWN,
                         payload='외부 전송 없음' if mock else '가린 문안 조항·명료성 질문', optional=True))
    return rows


def text(rows):
    stages = {'review': '검토', 'reasons': '반응 수집·정리', 'distribution': '분포 판단', 'clarity': '명료성 점검', 'all': '전체', 'law_extract': '법령 주장 추출', 'law_judge': '법령 근거 판단', 'law_mcp': '법령 원문 조회'}
    return '\n'.join(f"보내는 곳: {stages.get(r['stage'], r['stage'])} · {r['provider']} · {r['label']} · {r['payload']}" +
                     (' · 선택 사용' if r['optional'] else '') for r in rows)
