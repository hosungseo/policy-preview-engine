"""Free P1 comparison: line preservation, dates, times and money; no model calls."""
from collections import Counter
from difflib import SequenceMatcher
import hashlib
import json
import re

from . import lines

RULE = "intent/1"
NOTICE = "값과 표지만 대조했습니다. 정책 내용이 같다는 보증은 아닙니다."


def values(text):
    result = {"date": [], "time": [], "money": []}
    for match in re.finditer(r"(?:(\d{4})[.년/-]\s*)?(\d{1,2})[.월/-]\s*(\d{1,2})[.일]?", text):
        year, month, day = match.groups()
        if 1 <= int(month) <= 12 and 1 <= int(day) <= 31:
            result["date"].append(f"{year or ''}-{int(month):02d}-{int(day):02d}")
    for match in re.finditer(r"(오전|오후)?\s*(\d{1,2})(?::(\d{2})|시(?:\s*(\d{1,2})분)?)", text):
        ampm, hour, minute, korean_minute = match.groups()
        hour = int(hour)
        if ampm:
            hour = hour % 12 + (12 if ampm == "오후" else 0)
        result["time"].append(f"{hour:02d}:{int(minute or korean_minute or 0):02d}")
    for match in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*([천만억]?)\s*원", text):
        amount, scale = match.groups()
        result["money"].append(str(int(float(amount.replace(",", "")) * {"": 1, "천": 1000, "만": 10000, "억": 100000000}[scale])))
    return {key: sorted(value) for key, value in result.items()}


def align(base, target):
    """Match exact lines first (including moves), then conservative edited anchors."""
    pairs, remaining = {}, set(range(len(target)))
    for i, row in enumerate(base):
        exact = [j for j in remaining if lines.norm(row["text"]) == lines.norm(target[j]["text"])]
        if exact:
            j = min(exact, key=lambda j: abs(i - j))
            pairs[i] = j
            remaining.remove(j)
    for i, row in enumerate(base):
        if i in pairs or not remaining:
            continue
        ranked = [(SequenceMatcher(None, lines.norm(row["text"]), lines.norm(target[j]["text"])).ratio(), -abs(i - j), j) for j in remaining]
        score, _, j = max(ranked)
        if score >= .6:
            pairs[i] = j
            remaining.remove(j)
    return pairs, sorted(remaining)


def compare(original, revised, *, source="edited"):
    base, target = lines.split(original), lines.split(revised)
    pairs, new = align(base, target)
    alignment = dict(same=0, changed=0, split=0, missing=0, duplicated=0, new_heading=0, new_sentence=0)
    items, totals = [], {key: [0, 0] for key in values("")}
    original_values = values(original)

    def item(kind, category, old_line, old, new_line, value, anchor=""):
        in_original = bool(value) and all(v in original_values.get(category, []) for v in value) if isinstance(value, list) else False
        allowed = ["dept_confirmed"]
        if kind.startswith("value_") and source.startswith(("fix:", "edited")) and in_original:
            allowed.insert(0, "intended")
        key = [RULE, kind, category, old_line or "new" + anchor, old, value]
        items.append(dict(item_id="ti_" + hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:10],
                          item_kind=kind, severity="block", code="B4", category=category, source=source,
                          base=dict(line=old_line, value=old), target=dict(line=new_line, value=value),
                          new_value_in_original=in_original, allowed_release=allowed, release=None))

    for i, row in enumerate(base):
        if i not in pairs:
            alignment["missing"] += 1
            item("line_missing", "line", row["n"], row["text"], None, None)
            continue
        other = target[pairs[i]]
        alignment["same" if lines.norm(row["text"]) == lines.norm(other["text"]) else "changed"] += 1
        old_values, new_values = values(row["text"]), values(other["text"])
        for category, old in old_values.items():
            value = new_values[category]
            totals[category][0] += len(old)
            totals[category][1] += len(value)
            if old != value:
                item("value_changed" if old and value else "value_added" if value else "value_missing",
                     category, row["n"], old, other["n"], value)
    for j in new:
        row = target[j]
        if lines.allowed_new_heading(row["text"]):
            alignment["new_heading"] += 1
        elif any(lines.norm(row["text"]) == lines.norm(b["text"]) for b in base):
            alignment["duplicated"] += 1
            item("line_duplicated", "line", None, None, row["n"], row["text"], f"@{j}")
        else:
            alignment["new_sentence"] += 1
            previous = [(i, k) for i, k in pairs.items() if k < j]
            anchor = max(previous, key=lambda p: p[1])[0] if previous else -1
            occurrence = sum(anchor < k <= j for k in new)
            item("new_sentence", "line", None, None, row["n"], row["text"], f"@{anchor}#{occurrence}")
    return dict(schema="pp.intent/1", rule_version=RULE, alignment=alignment,
                categories={k: dict(base_n=a, target_n=b, result="same" if a == b and not any(i["category"] == k for i in items) else "changed") for k, (a, b) in totals.items()},
                items=items, open_blocks=len(items), released_blocks=0, notice=NOTICE)
