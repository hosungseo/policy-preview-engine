"""Versioned line numbering; independent of the existing ask segmentation."""
import re

from . import segment

RULE = "lines/1"
_END = re.compile(r"(?:다\.|요\.|[!?])$")
_FIRST = re.compile(r"^(?:[□■◆◇▣]|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.|\d{1,2}\.\s|[가나다라마바사아자차카타파하]\.\s)|^(?:\[.*\]|【.*】|<.*>)$")
_SECOND = re.compile(r"^(?:[○●◦①-⑳]|\(\d+\)|[가나다라마바사아자차카타파하]\))")
# A conservative guard also covers values outside P1's comparison categories.
_VALUE = re.compile(r"\d|[일이삼사오육칠팔구십백천만억]+\s*(?:원|세|대|명|개월|시간|퍼센트)|반년")


def norm(text):
    return segment._norm_map(text)[0]


def allowed_new_heading(text):
    text = text.strip()
    from . import intent_check
    extracted = intent_check.values(text)
    value_keys = ('date', 'time', 'range', 'period', 'money', 'ratio', 'age', 'quantity')
    return (bool(text) and len(text) <= 30 and not _END.search(text) and not _VALUE.search(text)
            and not any(extracted[key] for key in value_keys))


def kind(text, following=""):
    if text.count("|") >= 2 or "\t" in text:
        return "table_row"
    if _FIRST.search(text):
        return "heading1"
    if _SECOND.search(text) and len(text) <= 30 and not _END.search(text):
        return "heading2"
    if following and allowed_new_heading(text):
        return "heading1"
    return "body"


def split(text):
    rows = []
    for raw in text.splitlines():
        if not raw.strip():
            if rows:
                rows[-1]["blank_after"] += 1
            continue
        parts = re.split(r"(?<=[.!?])\s+(?=\S)", raw.strip()) if len(raw) > 200 else [raw.strip()]
        for part in parts:
            rows.append(dict(n=f"L{len(rows) + 1:03d}", text=part, blank_after=0))
    for i, row in enumerate(rows):
        row["kind"] = kind(row["text"], rows[i + 1]["text"] if i + 1 < len(rows) else "")
    return rows


def render(rows):
    return "\n".join(row["text"] + "\n" * row.get("blank_after", 0) for row in rows)
