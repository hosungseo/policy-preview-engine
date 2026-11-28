"""Deterministic fake answers per task, for tests and dry runs only.

Mock bundles are written to web/dev-runs and refused by the public export.
"""
from __future__ import annotations

import re

from . import config
from .llm import mock_handler, seed_of

_POLICY = re.compile(r"\[정책\]\n(.*?)\n\[/정책\]", re.DOTALL)
_RIDS = re.compile(r"^(r\d+)\|", re.MULTILINE)
_OCCUPATIONS = re.compile(r"^- (.+)$", re.MULTILINE)
_GROUPS = re.compile(r"^## 그룹: (.+)$", re.MULTILINE)
_ISSUES = re.compile(r"^(i\d+)\|", re.MULTILINE)


@mock_handler("target")
def _target(system: str, prompt: str) -> dict:
    return {"filters": [{"age_min": 60}], "keywords": ["지하철로"],
            "semantic_query": "지하철로 출퇴근하는 사람", "rationale": "MOCK"}


@mock_handler("react")
def _react(system: str, prompt: str) -> dict:
    s = seed_of(prompt)
    found = _POLICY.search(prompt)
    flat = " ".join((found.group(1) if found else "").split())
    start = s % max(1, len(flat) - 16)
    return {
        "support": s % 5 - 2,
        "impact": config.IMPACTS[s % 3],
        "trigger_quote": flat[start:start + 14],
        "reason": "체험용 가짜 문장입니다. 실제 현장에서 당사자 이야기를 직접 확인하세요.",
        "concerns": [f"우려{s % 4}"],
        "hopes": [],
        "suggestion": f"MOCK 제안 {s % 3}" if s % 2 else "",
        "would_comment": s % 3 == 0,
        "channel": ["주민센터", "경로당", "유튜브"][s % 3],
    }


@mock_handler("cluster")
def _cluster(system: str, prompt: str) -> dict:
    ids = _RIDS.findall(prompt)
    k = 3 if len(ids) >= 3 else 1
    groups = [ids[i::k] for i in range(k)]
    return {"issues": [{"title": f"MOCK 쟁점 {i + 1}", "stance": config.STANCES[i % 3],
                        "summary": "MOCK 요약", "member_ids": g} for i, g in enumerate(groups) if g]}


_SOURCES = re.compile(r"^(c\d+)\|", re.MULTILINE)
_SEGMENTS = re.compile(r"^(s\d+)\|", re.MULTILINE)


@mock_handler("amend")
def _amend(system: str, prompt: str) -> dict:
    segs = _SEGMENTS.findall(prompt)
    return {"items": [{"source": c, "title": f"MOCK 수정안 {i + 1}", "text": f"[수정안] MOCK 수정 문장 {i + 1}.",
                       "segment": segs[i % len(segs)] if segs else None} for i, c in enumerate(_SOURCES.findall(prompt))]}


@mock_handler("occupation")
def _occupation(system: str, prompt: str) -> dict:
    return {"map": {o: config.OCCUPATION_MAJORS[seed_of(o) % 10] for o in _OCCUPATIONS.findall(prompt)}}


@mock_handler("outreach")
def _outreach(system: str, prompt: str) -> dict:
    return {"items": [{"group": g, "method": "MOCK 방문 간담회", "where": "MOCK 장소",
                       "when": "MOCK 시기", "why": "MOCK 이유"} for g in _GROUPS.findall(prompt)]}


@mock_handler("hearing")
def _hearing(system: str, prompt: str) -> dict:
    return {"text": f"MOCK 발언 {seed_of(prompt) % 1000}입니다. 제 생각은 이렇습니다."}


@mock_handler("hearing_summary")
def _hearing_summary(system: str, prompt: str) -> dict:
    return {"agreements": ["MOCK 합의"], "disagreements": ["MOCK 이견"], "missing": ["MOCK 추가 청취 대상"]}


@mock_handler("qa")
def _qa(system: str, prompt: str) -> dict:
    ids = _ISSUES.findall(prompt) or ["i1"]
    return {"items": [{"question": f"MOCK 질문 {n + 1}", "answer": "MOCK 답변 방향",
                       "issue_id": ids[n % len(ids)]} for n in range(3)]}
_REVIEW_FORMAT_FAILURES = {}


@mock_handler('law_extract')
def _law_extract(system, prompt):
    from .law_mcp_stub import extract
    return extract(prompt)


@mock_handler('law_judge')
def _law_judge(system, prompt):
    from .law_mcp_stub import judge
    return judge(prompt)


@mock_handler("review_lens")
def _review_lens(system, prompt):
    """Document-only synthetic opinions, including two deliberately unsafe proposals."""
    from . import intent_check
    lens = re.search(r"관점:(\w+)", prompt)[1]
    rows = re.findall(r"^(L\d+)\|(.+)$", prompt, re.MULTILINE)
    if lens == "plain" and "모의 형식 오류" in prompt:
        key = tuple(rows)
        attempts = _REVIEW_FORMAT_FAILURES.get(key, 0)
        _REVIEW_FORMAT_FAILURES[key] = attempts + 1
        if attempts < 2:
            return {"findings": "deliberately invalid"}
    findings = []

    def finding(row, severity="fix", code=None, fix=None):
        n, text = row
        return dict(severity=severity, code=code, spans=[dict(start=n, end=n, quote=text)],
                    problem="모의 지적(가짜): 문안에서 확인할 곳입니다.", reason="실제 시민 의견이 아닙니다.", fix=fix or {"op": "none"})

    if not rows:
        return {"findings": []}
    if lens == "plain":
        for n, text in rows:
            if "제출하여 주시기 바랍니다" in text:
                findings.append(finding((n, text), fix=dict(op="replace", line=n, from_quote="제출하여 주시기 바랍니다", to="제출해 주세요")))
        bad = finding(rows[0])
        bad["spans"][0]["quote"] = "원문에는 없는 틀린 인용 문장"
        findings.append(bad)
    elif lens == "structure":
        contact = next((row for row in rows if "문의" in row[1]), None)
        if contact and len(rows) > 2 and rows.index(contact) != 2:
            findings.append(finding(contact, fix={"op": "move", "from": contact[0], "to": contact[0], "after": rows[1][0]}))
    elif lens == "staff":
        timed = [row for row in rows if intent_check.values(row[1])["time"] and "마감" in row[1]]
        if len({v for _, text in timed for v in intent_check.values(text)["time"]}) > 1:
            conflict = finding(timed[0], "block", "B1")
            conflict["spans"].append(dict(start=timed[-1][0], end=timed[-1][0], quote=timed[-1][1]))
            findings.append(conflict)
    elif lens == "scope":
        for n, text in rows:
            if "50,000원" in text:
                findings.append(finding((n, text), fix=dict(op="replace", line=n, from_quote="50,000원", to="60,000원")))
                break
    elif lens == "citizen":
        findings.append(finding(rows[0], "nice"))
    return {"findings": findings}
