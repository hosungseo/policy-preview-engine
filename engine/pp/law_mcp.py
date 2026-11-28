"""Bounded public-law lookup. A model never receives a tool or transport handle."""
import asyncio
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import threading
import time

from . import config, jev, monthly, net, provider_safety

ENDPOINT = 'https://www.law.go.kr/lawmcp'
MAX_CALLS, TIMEOUT, TTL, RUN_SECONDS = 60, 60, 86400, 600
LIMITER = jev.RateLimiter(2)
SLOTS = threading.BoundedSemaphore(2)
FIELDS = {
    'search_law_name': {'query'}, 'search_ordinances': {'query'},
    'get_article_list': {'mst'}, 'get_upcoming_changes': {'mst'},
    'search_articles_in_law': {'mst', 'query'},
    'compare_ordinance_with_law': {'mst', 'no'},
    'get_article': {'mst', 'no', 'hang', 'ho', 'mok'},
    'get_attached_form': {'mst', 'no'},
    'get_law_as_of_date': {'mst', 'no', 'hang', 'ho', 'mok', 'date'},
    'get_ordinance': {'mst', 'no'}, 'verify_citations': {'citations'},
}


class GuardBlocked(ValueError):
    pass


class LookupFailed(RuntimeError):
    pass


# Canonical title from the pinned, approved ordinance fixture. Only a known title
# may contain a long source overlap; arbitrary extractor text never gains this trust.
CANONICAL_TITLES = {'행정기본법', '공무원 제안 규정', '건축법', '주차장법',
                    '부산광역시 주차장 설치 및 관리 조례'}


def title_query(value, ordinance=False):
    suffix = r'조례' if ordinance else r'(?:법|법률|시행령|시행규칙|규정)'
    return (len(value) <= 80 and re.fullmatch(r'[가-힣A-Za-z·ㆍ() ]+' + suffix, value)
            and not re.search(r'지급하는|시행하는|수에 따라|경우에는|합니다|됩니다|하여야|해야|\n|\r', value)
            and (not ordinance or re.match(r'[가-힣]+(?:시|도|군|구) ', value)))


def overlap_bytes(value, notice):
    """Count shared outbound bytes, including a title inside a compiled citation."""
    if value in notice:
        return len(value.encode('utf-8'))
    shared = set()
    for i in range(max(0, len(value) - 11)):
        if value[i:i + 12] in notice:
            shared.update(range(i, i + 12))
    return sum(len(value[i].encode('utf-8')) for i in shared)


class Guard:
    def __init__(self, notice):
        self.notice = notice
        self.serials = set()
        self.citations = set()
        self.names = {'행정기본법'}

    def check(self, tool, args):
        if tool not in FIELDS or not isinstance(args, dict) or args.keys() - FIELDS[tool] or not args:
            raise GuardBlocked('law_outbound_blocked')
        for key, value in args.items():
            if not isinstance(value, str) or not value or len(value) > 500:
                raise GuardBlocked('law_outbound_blocked')
            if provider_safety.redact(value) != value:
                raise GuardBlocked('law_outbound_blocked')
            if re.search(r'⟦|@|(?:01[016789][- ]?\d{3,4}[- ]?\d{4})|\d{6}[- ]?[1-4]\d{6}', value):
                raise GuardBlocked('law_outbound_blocked')
            if key == 'mst' and value not in self.serials:
                raise GuardBlocked('law_outbound_blocked')
            if key in {'no', 'hang', 'ho'} and not re.fullmatch(r'\d{1,4}(?:의\d{1,3})?(?:,\d{1,4}(?:의\d{1,3})?)*', value):
                raise GuardBlocked('law_outbound_blocked')
            if key == 'mok' and not re.fullmatch('[가-하]', value):
                raise GuardBlocked('law_outbound_blocked')
            if key == 'date':
                try:
                    assert len(value) == 8
                    datetime.strptime(value, '%Y%m%d')
                except (ValueError, AssertionError):
                    raise GuardBlocked('law_outbound_blocked') from None
            if key == 'query':
                if tool == 'search_law_name':
                    valid = title_query(value) and value in self.names and value in CANONICAL_TITLES
                elif tool == 'search_ordinances':
                    valid = title_query(value, ordinance=True) and value in self.names and value in CANONICAL_TITLES
                else:
                    valid = bool(re.fullmatch('[가-힣]{1,10}', value))
                if not valid:
                    raise GuardBlocked('law_outbound_blocked')
            if key == 'citations' and value not in self.citations:
                raise GuardBlocked('law_outbound_blocked')
            if key != 'citations' and any(value[i:i+12] in self.notice for i in range(max(0, len(value) - 11))) and not (key == 'query' and value in CANONICAL_TITLES):
                raise GuardBlocked('law_outbound_blocked')
        required = {'query'} if tool.startswith('search_') and tool != 'search_articles_in_law' else {'citations'} if tool == 'verify_citations' else {'mst'}
        if tool == 'search_articles_in_law':
            required |= {'query'}
        if tool == 'get_law_as_of_date':
            required |= {'date'}
        if not required <= args.keys() or (tool in {'get_article', 'get_ordinance', 'get_attached_form', 'get_law_as_of_date'} and 'no' not in args):
            raise GuardBlocked('law_outbound_blocked')


def clean_response(value):
    """Persist only public source fields, never headers, SDK metadata or remote errors."""
    if not isinstance(value, dict):
        raise LookupFailed('law_response_invalid')
    result = {}
    for key in ('hits', 'nodes', 'upcoming'):
        if key in value:
            fields = {'name', 'mst', 'ef_yd', 'type'} if key == 'hits' else {'ref', 'kind', 'effective', 'text', 'url'} if key == 'nodes' else {'ef_yd', 'summary_ref'}
            rows = value[key]
            if not isinstance(rows, list) or len(rows) > 500:
                raise LookupFailed('law_response_invalid')
            result[key] = [{k: provider_safety.redact(v) for k, v in r.items() if k in fields and isinstance(v, str) and len(v) <= 100000}
                           for r in rows if isinstance(r, dict)]
            if key == 'nodes':
                for row in result[key]:
                    row['sha256'] = hashlib.sha256(row.get('text', '').encode()).hexdigest()
    if type(value.get('verified')) is bool:
        result['verified'] = value['verified']
    return result


async def _request(tool, args, timeout=TIMEOUT):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    # Fixed origin, no credential headers, no environment proxies, no redirect hops.
    async with net.public_mcp_client(timeout) as http:
        async with streamable_http_client(ENDPOINT, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool, args)
                if result.isError:
                    raise LookupFailed('law_tool_failed')
                if isinstance(result.structuredContent, dict):
                    return result.structuredContent
                texts = [c.text for c in result.content if c.type == 'text']
                return json.loads('\n'.join(texts))


def transport(tool, args, timeout=TIMEOUT):
    try:
        return asyncio.run(asyncio.wait_for(_request(tool, args, timeout), timeout))
    except Exception:
        raise LookupFailed('law_transport_failed') from None


class Client:
    def __init__(self, notice, *, replay=None, clock=time.monotonic, sleep=time.sleep):
        self.guard = Guard(notice)
        self.replay, self.clock, self.sleep = replay, clock, sleep
        self.started = clock()
        self.outbound = dict(law_mcp_calls=0, by_tool={}, guard_blocked=0, notice_chars=0, notice_bytes=0)
        self.requests = []
        self.directory = Path(config.data_dir()) / 'law-cache' / ('mock' if replay else 'real')

    def call(self, tool, **args):
        try:
            self.guard.check(tool, args)
        except GuardBlocked:
            self.outbound['guard_blocked'] += 1
            raise
        if self.clock() - self.started >= RUN_SECONDS:
            raise LookupFailed('law_runtime_limit')
        key = hashlib.sha256(json.dumps([tool, args], sort_keys=True).encode()).hexdigest()
        cache = self.directory / (key + '.json')
        # Stage zero proves current connectivity before paid extraction, not old data.
        health = tool == 'search_law_name' and args.get('query') == '행정기본법'
        if not health and cache.exists() and time.time() - cache.stat().st_mtime < TTL:
            try:
                return clean_response(json.loads(cache.read_text(encoding="utf-8")))
            except (OSError, ValueError, LookupFailed):
                pass
        for attempt in range(3):
            if self.outbound['law_mcp_calls'] >= MAX_CALLS or self.clock() - self.started >= RUN_SECONDS:
                raise LookupFailed('law_lookup_limit')
            if not self.replay:
                LIMITER.wait()
            self.outbound['law_mcp_calls'] += 1
            # Count the exact UTF-8 bytes of overlapping argument values, including
            # legitimate titles and citations. Cached requests transmit no bytes.
            self.outbound['notice_chars'] += sum(overlap_bytes(v, self.guard.notice) for v in args.values())
            self.outbound['notice_bytes'] = self.outbound['notice_chars']
            by_tool = self.outbound['by_tool']
            by_tool[tool] = by_tool.get(tool, 0) + 1
            self.requests.append(dict(tool=tool, args=dict(args)))
            try:
                with SLOTS:
                    remaining = RUN_SECONDS - (self.clock() - self.started)
                    if remaining <= 0:
                        raise LookupFailed('law_runtime_limit')
                    response = clean_response(self.replay.request(tool, args) if self.replay else transport(tool, args, min(TIMEOUT, remaining)))
                self.directory.mkdir(parents=True, exist_ok=True)
                if not health:
                    monthly._write(cache, response)
                logs = self.directory / 'log'
                logs.mkdir(exist_ok=True)
                monthly._write(logs / (key + '.json'), dict(tool=tool, args=args, response=response))
                return response
            except Exception:
                if attempt == 2:
                    raise LookupFailed('law_lookup_failed') from None
                if not self.replay:
                    self.sleep(2 ** attempt)
        raise LookupFailed('law_lookup_failed')
