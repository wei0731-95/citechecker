"""SPEC_V6 Phase 6.3: mask personal data in the text sent to the AI service (never in the report).

Masked: national ID / resident certificate numbers, 統一編號 (only after the word), mobile and
landline numbers, e-mail addresses, street addresses (縣／市 + 路／街 + 號). Names are NOT masked:
too easy to remove legal content by mistake; the form keeps asking the user to remove them.
Measured on every claim sentence of eval/testset_v2.jsonl: 0 characters replaced (docs/PROGRESS.md).
"""
import re

_CJK = "一-鿿"
_NUM = "0-9０-９〇○零一二三四五六七八九十百"
_CITY = ("(?:[臺台](?:北|中|南|東)|新北|桃園|高雄|基隆|新竹|嘉義|苗栗|彰化|南投|雲林|屏東|宜蘭|花蓮|澎湖|金門|連江)[縣市]")
RULES: list[tuple[str, re.Pattern]] = [
    ("［電子郵件］", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("［身分證］", re.compile(r"(?<![A-Za-z0-9])[A-Z][12890ABCD]\d{8}(?![A-Za-z0-9])")),
    ("［統一編號］", re.compile(r"(?<=統一編號)[：:\s為]*\d{8}(?!\d)|(?<=統編)[：:\s為]*\d{8}(?!\d)")),
    ("［電話］", re.compile(r"(?<!\d)09\d{2}[-\s]?\d{3}[-\s]?\d{3}(?!\d)")),
    ("［電話］", re.compile(r"(?<!\d)(?:\(0\d{1,2}\)|0\d{1,2}-)\s?\d{3,4}-?\d{4}(?!\d)")),
    ("［地址］", re.compile(
        rf"{_CITY}[{_CJK}]{{0,4}}?(?:[區鄉鎮市])?[{_CJK}{_NUM}]{{0,8}}?(?:路|街|大道)"
        rf"(?:[{_NUM}]+段)?(?:[{_NUM}]+巷)?(?:[{_NUM}]+弄)?[{_NUM}]+(?:之[{_NUM}]+)?號"
        rf"(?:[{_NUM}]+樓)?(?:之[{_NUM}]+)?")),
]


def redact(text: str) -> tuple[str, int]:
    """(masked text, number of places masked)."""
    n = 0
    for label, pat in RULES:
        def sub(m, label=label):
            nonlocal n
            n += 1
            prefix = re.match(r"[：:\s為]*", m.group(0)).group(0) if label == "［統一編號］" else ""
            return prefix + label
        text = pat.sub(sub, text)
    return text, n


def redact_claims(citations) -> tuple[dict[int, str], int]:
    """Replace claim_sentence in place; return ({id(c): original}, places masked in distinct sentences)."""
    originals, seen, total = {}, {}, 0
    for c in citations:
        s = getattr(c, "claim_sentence", None)
        if not s:
            continue
        if s not in seen:
            seen[s] = redact(s)
            total += seen[s][1]
        masked, n = seen[s]
        if n:
            originals[id(c)] = s
            c.claim_sentence = masked
    return originals, total


def restore_claims(citations, originals: dict[int, str]) -> None:
    for c in citations:
        if id(c) in originals:
            c.claim_sentence = originals[id(c)]
