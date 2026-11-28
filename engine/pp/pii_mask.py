"""Deterministic masking for review prompts; mappings remain request local."""
from collections import Counter
import re

RULE = "pii/1"
_PATTERNS = (
    ("등록번호", r"(?<!\d)\d{6}\s*[- ]\s*[1-8]\d{6}(?!\d)"),
    ("휴대전화", r"(?<!\d)01[016789][.\s-]?\d{3,4}[.\s-]?\d{4}(?!\d)"),
    ("이메일", r"[\w.+-]+@(?!(?:[\w.-]*\.)?(?:go|korea)\.kr(?![\w.-]))[\w.-]+\.[A-Za-z]{2,}"),
    ("계좌", None),  # bank context is handled separately below
    ("차량번호", r"(?<!\d)\d{2,3}[가-힣]\s?\d{4}(?!\d)"),
    ("상세주소", r"\d+(?:동|층)\s*\d+호|\d+(?:-\d+)?번지\s*\d+호"),
    ("이름", r"[가-힣](?:\*|○)[가-힣]|[가-힣]OO"),
)


def mask(text):
    counts, mapping, reverse = Counter(), {}, {}

    def marker(label, value):
        key = (label, value)
        if key not in reverse:
            counts[label] += 1
            token = f"⟦{label}{counts[label]}⟧"
            mapping[token] = value
            reverse[key] = token
        return reverse[key]

    for label, pattern in _PATTERNS:
        if label == "계좌":
            text = re.sub(r"((?:[가-힣]+은행|농협|수협|신협|새마을금고).{0,12}?)(\d{2,6}-\d{2,6}-\d{2,8})",
                          lambda m: m[1] + marker(label, m[2]), text)
        else:
            text = re.sub(pattern, lambda m: marker(label, m[0]), text)
    return text, dict(counts), mapping


def restore(text, mapping):
    for token, value in mapping.items():
        text = text.replace(token, value)
    return text
