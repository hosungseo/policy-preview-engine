"""Independent document reviewers with verified citations and mandatory field checks."""
from copy import deepcopy
from contextlib import nullcontext
import json
import re

from . import config, recipients, budget, case, intent_check, lines, llm, mcp_setup, pii_mask, prompts, review_safety, run_progress, segment

LENSES = tuple(prompts.REVIEW_LENSES)


def check_fields(finding, rows):
    from . import review_safety
    return review_safety.check_fields(finding, rows)


def validate(data):
    findings = data.get("findings") if isinstance(data, dict) else None
    if not isinstance(findings, list) or len(findings) > 12:
        raise ValueError("invalid findings")
    clean = []
    def text(value):
        if not isinstance(value, str) or len(value) > 30_000:
            raise ValueError("invalid text")
        return value
    for finding in findings:
        if not isinstance(finding, dict) or finding.get("severity") not in {"block", "fix", "nice"}:
            raise ValueError("invalid finding")
        spans = finding.get("spans")
        if not isinstance(spans, list) or not 1 <= len(spans) <= 3:
            raise ValueError("invalid spans")
        normalized = []
        for span in spans:
            if not isinstance(span, dict) or any(not isinstance(span.get(k), str) for k in ("start", "end", "quote")):
                raise ValueError("invalid span")
            normalized.append({k: text(span[k]) for k in ("start", "end", "quote")})
        fix = finding.get("fix")
        fields = {"none": (), "replace": ("line", "from_quote", "to"), "move": ("from", "to", "after"),
                  "insert": ("after", "text"), "split": ("line",)}
        if not isinstance(fix, dict) or fix.get("op") not in fields:
            raise ValueError("invalid fix")
        safe_fix = {"op": fix["op"], **{k: text(fix.get(k)) for k in fields[fix["op"]]}}
        identifiers = ("from", "to", "after") if fix["op"] == "move" else ("line",) if fix["op"] in {"replace", "split"} else ("after",) if fix["op"] == "insert" else ()
        if any(not re.fullmatch(r"L\d{3,5}", safe_fix[key]) for key in identifiers):
            raise ValueError("invalid line identifier")
        if fix["op"] == "split":
            parts = fix.get("parts")
            if not isinstance(parts, list) or not 1 <= len(parts) <= 12:
                raise ValueError("invalid parts")
            safe_fix["parts"] = [text(part) for part in parts]
        code = finding.get("code")
        code = code if code in ("B1", "B2", "B3", "B4", "B5") else None
        clean.append(dict(severity=finding["severity"], code=code, spans=normalized,
                          problem=text(finding.get("problem")), reason=text(finding.get("reason")), fix=safe_fix))
    return {"findings": clean}


def fix_status(fix, rows):
    by_id = {row["n"]: row["text"] for row in rows}
    if fix.get("op") == "none":
        return "none"
    source = by_id.get(fix.get('line', fix.get('after')), '')
    generated = [fix[k] for k in ('to', 'text') if isinstance(fix.get(k), str)] + fix.get('parts', [])
    if any(len(lines.split(text)) > 1 for text in generated):
        return 'invalid'
    if any(set(re.findall(r"⟦[^⟧]+⟧", text)) - set(re.findall(r"⟦[^⟧]+⟧", source)) for text in generated):
        return 'invalid'
    if fix.get("op") == "replace":
        if any(not isinstance(fix.get(k), str) for k in ("line", "from_quote", "to")):
            return "invalid"
        original = by_id.get(fix["line"], "")
        if not fix["from_quote"] or original.count(fix["from_quote"]) != 1:
            return "invalid"
        if len(lines.split(original.replace(fix["from_quote"], fix["to"], 1))) != 1:
            return "invalid"
        if set(re.findall(r"⟦[^⟧]+⟧", fix["to"])) - set(re.findall(r"⟦[^⟧]+⟧", original)):
            return "invalid"
        if intent_check.policy_values(fix['from_quote']) != intent_check.policy_values(fix['to']):
            return 'policy_change'
        before, after = intent_check.values(fix['from_quote']), intent_check.values(fix['to'])
        if ((before['reference'] and not after['reference']) or
                (len(before['negation']) > len(after['negation']) and len(before['obligation']) < len(after['obligation']))):
            return 'needs_staff'
        return 'ready'
    if fix.get("op") == "move":
        if any(fix.get(k) not in by_id for k in ("from", "to", "after")):
            return "invalid"
        positions = {row['n']: i for i, row in enumerate(rows)}
        return "ready" if positions[fix['from']] <= positions[fix['to']] and not positions[fix['from']] <= positions[fix['after']] <= positions[fix['to']] else "invalid"
    if fix.get('op') == 'insert':
        if fix.get('after') not in by_id or not isinstance(fix.get('text'), str):
            return 'invalid'
        start = next(i for i, row in enumerate(rows) if row['n'] == fix['after']) + 1
        following = []
        for row in rows[start:]:
            if row.get('kind') in {'heading1', 'heading2'}:
                break
            following.append(row['text'])
        return intent_check.heading_status(fix['text'], '\n'.join(following))
    if fix.get('op') == 'split':
        parts = fix.get('parts')
        if fix.get('line') not in by_id or not isinstance(parts, list) or any(not isinstance(p, str) or not p.strip() for p in parts):
            return 'invalid'
        return 'ready' if intent_check.split_matches(source, parts) else 'policy_change'
    return "invalid"


def _same_target(a, b):
    af, bf = a["fix"], b["fix"]
    if af.get("op") != bf.get("op"):
        return False
    if af.get("op") == "replace":
        return (af.get("line"), af.get("from_quote")) == (bf.get("line"), bf.get("from_quote"))
    if af.get("op") == "move":
        return (af.get("from"), af.get("to")) == (bf.get("from"), bf.get("to"))
    return af.get("op") == "none" and [lines.norm(s["quote"]) for s in a["spans"]] == [lines.norm(s["quote"]) for s in b["spans"]]


def run(version, requested, limits):
    from . import service
    mock = mcp_setup.mock_mode()
    if not mock and llm.provider() not in {"anthropic","openai","google","upstage"}:
        raise mcp_setup.SetupError("unsupported_provider")
    run_progress.report("preparing")
    # Number before masking: substitutions cannot change the line contract.
    masked_text, counts, mapping = pii_mask.mask("\n".join(r["n"] + "|" + r["text"] for r in version["lines"]))
    masked_rows = [{"n": row.split("|", 1)[0], "text": row.split("|", 1)[1]} for row in masked_text.splitlines()]
    findings, lenses, dropped, merged, adjusted = [], [], dict(quote_mismatch=0, safety=0), 0, 0
    ledger = budget.current() or budget.Budget(limits, path=None)
    with (nullcontext(ledger) if budget.current() else ledger.scope()):
        run_progress.report("reviewing")
        for lens in requested:
            before = len(ledger.entries)
            system, prompt = prompts.review_lens(lens, masked_text)
            try:
                data = llm.complete_json("review_lens", system, prompt, model="mock" if mock else service.active_model(), validate=validate, retries=1)
            except budget.BudgetExceeded:
                lenses.append(dict(id=lens, status="stopped_at_cap", calls=len(ledger.entries) - before))
                continue
            except llm.LLMError:
                lenses.append(dict(id=lens, status="format_error", calls=len(ledger.entries) - before))
                continue
            lenses.append(dict(id=lens, status="ok", calls=len(ledger.entries) - before))
            for finding in data["findings"]:
                valid = True
                for span in finding["spans"]:
                    cited = "\n".join(r["text"] for r in review_safety.span_rows(masked_rows, [span]))
                    if len(span["quote"].strip()) < 4 or not segment.locate(span["quote"], cited):
                        valid = False
                        break
                    span["verified"] = True
                if not valid:
                    dropped["quote_mismatch"] += 1
                    continue
                finding, unsafe = check_fields(finding, masked_rows)
                dropped["safety"] += unsafe
                if finding is None:
                    continue
                finding["fix_status"] = fix_status(finding["fix"], masked_rows)
                finding.update(lenses=[lens], candidates=[], severity_adjusted=False)
                if finding["severity"] == "block" and finding.get("code") not in {"B1", "B2", "B3"}:
                    finding.update(severity="fix", code=None, severity_adjusted=True)
                    adjusted += 1
                findings.append(finding)
    run_progress.report("verifying")
    combined = []
    for finding in findings:
        match = next((f for f in combined if f.get("code") == finding.get("code")
                      and (finding.get("code") is not None or [lines.norm(s["quote"]) for s in f["spans"]] == [lines.norm(s["quote"]) for s in finding["spans"]])
                      and any(int(a["start"][1:]) <= int(b["end"][1:]) and int(b["start"][1:]) <= int(a["end"][1:]) for a in f["spans"] for b in finding["spans"])
                      and _same_target(f, finding)), None)
        if match:
            merged += 1
            match["lenses"] = sorted(set(match["lenses"] + finding["lenses"]))
            if {"nice": 0, "fix": 1, "block": 2}[finding["severity"]] > {"nice": 0, "fix": 1, "block": 2}[match["severity"]]:
                match["severity"] = finding["severity"]
            if match["fix"] != finding["fix"]:
                match["candidates"] = match["candidates"] or [deepcopy(match["fix"])]
                if finding["fix"] not in match["candidates"]:
                    match["candidates"].append(finding["fix"])
        else:
            combined.append(finding)
    # Restore only after verification; never persist the mapping as an artifact.
    combined = json.loads(pii_mask.restore(json.dumps(combined, ensure_ascii=False), {k: json.dumps(v, ensure_ascii=False)[1:-1] for k, v in mapping.items()}))
    combined.sort(key=lambda f: ({"block": 0, "fix": 1, "nice": 2}[f["severity"]], int(f["spans"][0]["start"][1:])))
    complete = all(lens["status"] == "ok" for lens in lenses)
    full = set(requested) == set(LENSES)
    run_progress.report("finalizing")
    return dict(schema="pp.review/1", scope="full" if full else "partial", status="completed" if complete else "incomplete",
                full_pass=full and complete, lenses=lenses, findings=combined,
                counts={s: sum(f["severity"] == s for f in combined) for s in ("block", "fix", "nice")},
                dropped=dropped, merged=merged, severity_adjusted=adjusted, masked=counts,
                unchanged_line_new_findings=None, model="mock" if mock else llm.model_label(config.REACT_MODEL), mode="mock" if mock else "real",
                input_hash=case.digest(json.dumps([masked_text, prompts.review_fingerprint(), pii_mask.RULE, lines.RULE, intent_check.RULE], ensure_ascii=False)),
                recipients=recipients.review(mock),
                budget=ledger.snapshot())
