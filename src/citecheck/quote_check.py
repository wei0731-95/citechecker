"""SPEC_V6 Phase 3: is the text inside the brief's quotation marks really in the judgment / article?

No AI. Every result can be reproduced from the brief and the database alone.

Attribution (measured first, see docs/PROGRESS.md "SPEC_V6 Phase 3"): in the 3,030 Supreme Court
judgments every quote that belongs to a citation sits in the same sentence as it, either right after
it (「第19條第1項後段明定：「…」」, 「本院…判決謂：「…」」) or right before it
(「…「…」（本院…判決意旨參照）」), at most 39 characters away. So a quote is given to a citation only
when nothing but at most `MAX_GAP` characters without a sentence end or another citation lies between.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from .models import QuoteStatus

MIN_CHARS = 10                 # quotes shorter than this (letters and digits only) are not checked
MAX_GAP = 40                   # characters between the citation and the quote
# Measured on eval/testset_v2.jsonl gold passages (docs/PROGRESS.md "SPEC_V6 Phase 3"):
# exact 1.0; 1-3 changed characters 0.80-0.98 (95 of 96 >= 0.85); 20% of characters changed
# 0.73-0.83; a passage of another judgment <= 0.80 (only the shared closing formula reaches it).
CLOSE_THRESHOLD = 0.85
_OPEN, _CLOSE = "「『“", "」』”"
_PAIR = dict(zip(_OPEN, _CLOSE))
_ELLIPSIS = re.compile(r"(?:…|⋯|\.{3,}|。{3,})+")
_BREAK = re.compile(r"[。；\n]")
_PUNCT = str.maketrans({",": "，", ";": "；", ":": "：", "(": "（", ")": "）", "?": "？", "!": "！",
                        "『": "「", "』": "」", "“": "「", "”": "」", "‘": "「", "’": "」", "臺": "台"})


def _ascii(ch: str) -> str:
    o = ord(ch)
    if 0xFF01 <= o <= 0xFF5E and ch not in "，；：（）？！":
        return chr(o - 0xFEE0)
    return ch


def norm_map(text: str) -> tuple[str, list[int]]:
    """Normalized text plus, for every output char, its index in `text`.

    Whitespace (incl. full-width spaces and the line breaks of the judgment files) is dropped,
    full-width letters/digits become ASCII, punctuation becomes full width, all quote marks become 「」.
    """
    out, idx = [], []
    for i, ch in enumerate(text):
        if ch.isspace():
            continue
        out.append(_ascii(ch).translate(_PUNCT))
        idx.append(i)
    return "".join(out), idx


def norm(text: str) -> str:
    return norm_map(text)[0]


def _word_len(s: str) -> int:
    return len(re.findall(r"\w", s))


# ------------------------------------------------------------------ finding quotes in the brief
def find_quotes(text: str) -> list[tuple[int, int]]:
    """(start, end) of the INSIDE of every outermost quotation; unclosed quotes are ignored."""
    out, stack = [], []
    for i, ch in enumerate(text):
        if ch in _OPEN and not (ch == "“" and stack and stack[-1][0] == "“"):
            stack.append((ch, i))
        elif ch in _CLOSE and stack and _PAIR[stack[-1][0]] == ch:
            _, s = stack.pop()
            if not stack:
                out.append((s + 1, i))
        elif _BREAK.match(ch) and ch == "\n":
            stack = []                                   # a quote never spans paragraphs
    return [(s, e) for s, e in out if _word_len(text[s:e]) >= MIN_CHARS]


def attach_quotes(text: str, citations) -> None:
    """Set `quoted_text` on statute and judgment citations (spans index into `text`).

    A quote right AFTER a citation wins over one right before another; a quote goes to one citation;
    if several qualify for one citation, the longest is kept.
    """
    quotes = find_quotes(text)
    cites = sorted(citations, key=lambda c: c.span.start)
    starts = [c.span.start for c in cites]

    def clean_gap(a: int, b: int) -> bool:
        if b - a > MAX_GAP or b < a or _BREAK.search(text[a:b]):
            return False
        return not any(a <= s < b for s in starts)

    taken: set[int] = set()
    best: dict[int, int] = {}
    for ci, c in enumerate(cites):                      # 1. quotes after the citation
        for qi, (qs, qe) in enumerate(quotes):
            if qs - 1 >= c.span.end and clean_gap(c.span.end, qs - 1):
                if ci not in best or qe - qs > quotes[best[ci]][1] - quotes[best[ci]][0]:
                    best[ci] = qi
    taken.update(best.values())
    for ci, c in enumerate(cites):                      # 2. quotes before it, still unclaimed
        if ci in best:
            continue
        for qi, (qs, qe) in enumerate(quotes):
            if qi in taken or qe + 1 > c.span.start:
                continue
            if clean_gap(qe + 1, c.span.start):
                if ci not in best or qe - qs > quotes[best[ci]][1] - quotes[best[ci]][0]:
                    best[ci] = qi
        if ci in best:
            taken.add(best[ci])
    for ci, qi in best.items():
        qs, qe = quotes[qi]
        cites[ci].quoted_text = text[qs:qe]


# ------------------------------------------------------------------ checking one quote
def _best_window(q: str, src: str) -> tuple[float, int, int]:
    """Highest SequenceMatcher ratio of q against a window of src (score, start, end)."""
    if not q or not src:
        return 0.0, 0, 0
    L = len(q)
    for n in (4, 2):
        grams: dict[str, list[int]] = {}
        for i in range(len(src) - n + 1):
            grams.setdefault(src[i:i + n], []).append(i)
        votes: dict[int, int] = {}
        for qi in range(len(q) - n + 1):
            for p in grams.get(q[qi:qi + n], ())[:200]:
                votes[p - qi] = votes.get(p - qi, 0) + 1
        if votes:
            break
    else:
        return 0.0, 0, 0
    offsets = sorted(votes, key=lambda o: -votes[o])[:15]
    best = (0.0, 0, 0)
    sm = SequenceMatcher(autojunk=False)
    sm.set_seq2(q)
    for off in offsets:
        for d in range(-6, 7, 2):
            for dl in (-4, 0, 4):
                s = max(0, off + d)
                e = min(len(src), s + L + dl)
                if e <= s:
                    continue
                sm.set_seq1(src[s:e])
                r = sm.ratio()
                if r > best[0]:
                    best = (r, s, e)
    return _refine(q, src, best)


def _refine(q: str, src: str, best: tuple[float, int, int]) -> tuple[float, int, int]:
    """Snap the window to the stretch of src that actually lines up with q (no cut-off first word)."""
    r, s, e = best
    if r == 0:
        return best
    ws, we = max(0, s - len(q) // 2), min(len(src), e + len(q) // 2)
    sm = SequenceMatcher(None, q, src[ws:we], autojunk=False)
    blocks = [b for b in sm.get_matching_blocks() if b.size >= 2]
    if not blocks:
        return best
    ns = ws + blocks[0].b - min(blocks[0].a, 2) if blocks[0].a else ws + blocks[0].b
    tail = len(q) - (blocks[-1].a + blocks[-1].size)
    ne = ws + blocks[-1].b + blocks[-1].size + (min(tail, 2) if tail else 0)
    ns, ne = max(0, ns), min(len(src), ne)
    r2 = SequenceMatcher(None, q, src[ns:ne], autojunk=False).ratio()
    return (r2, ns, ne) if r2 >= r else best


def check_quote(quote: str, source: str) -> tuple[QuoteStatus, float | None, str | None]:
    """(status, similarity, nearest passage of `source` in its original form)."""
    if not quote or not source:
        return QuoteStatus.NOT_RUN, None, None
    src = norm(source)
    pieces = [norm(p) for p in _ELLIPSIS.split(quote)]
    pieces = [p.strip("，。；：、") for p in pieces]
    pieces = [p for p in pieces if p]
    if len(pieces) == 1 and pieces[0] in src:
        return QuoteStatus.EXACT, 1.0, None
    if len(pieces) > 1:
        pos, ok = 0, True
        for p in pieces:
            k = src.find(p, pos)
            if k < 0:
                ok = False
                break
            pos = k + len(p)
        if ok:
            return QuoteStatus.ELLIPSIS, 1.0, None
    q = "".join(pieces)
    score, s, e = _best_window(q, src)
    nearest = src[s:e] if e > s else None
    if score >= CLOSE_THRESHOLD and len(pieces) == 1:
        return QuoteStatus.CLOSE, round(score, 3), nearest
    if len(pieces) > 1:            # each piece judged on its own; all must be close
        worst, spans = 1.0, []
        for p in pieces:
            r, ps, pe = _best_window(p, src)
            worst = min(worst, r)
            spans.append((ps, pe))
        if worst >= CLOSE_THRESHOLD:
            a, b = min(x for x, _ in spans), max(y for _, y in spans)
            return QuoteStatus.CLOSE, round(worst, 3), src[a:b]
    return QuoteStatus.NOT_FOUND, round(score, 3), nearest


def diff_pieces(quote: str, nearest: str) -> list[tuple[str, str]]:
    """[(kind, text)] with kind 'same' / 'del' (only in the brief) / 'ins' (only in the source)."""
    a, b = norm(quote), norm(nearest)
    out = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            out.append(("same", a[i1:i2]))
        else:
            if i2 > i1:
                out.append(("del", a[i1:i2]))
            if j2 > j1:
                out.append(("ins", b[j1:j2]))
    return out


def apply_quote_checks(statutes, judgments, con) -> None:
    """Fill quote_status / quote_similarity / quote_nearest (citations already verified)."""
    for c in statutes:
        if c.quoted_text:
            # a pre-amendment article is never compared with the current text (SPEC_V6 4.1)
            src = c.article_text if c.status.value == "FOUND" and not c.pre_amendment else None
            c.quote_status, c.quote_similarity, c.quote_nearest = check_quote(c.quoted_text, src or "")
    for j in judgments:
        if not j.quoted_text:
            continue
        src = None
        if j.status.value == "FOUND" and j.jid:
            row = con.execute("SELECT full_text FROM judgments WHERE jid=?", (j.jid,)).fetchone()
            src = row[0] if row else None
        j.quote_status, j.quote_similarity, j.quote_nearest = check_quote(j.quoted_text, src or "")
