"""Rule-based segmentation of a Supreme Court civil judgment (SPEC 7.1). No LLM.

Pipeline: split into header / 主文 / 理由 / footer -> reflow hard-wrapped lines into
paragraphs -> assign a role per paragraph from its opening marker, with state
carry-over (an unmarked paragraph keeps the previous paragraph's role).
"""
import random
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .models import SegmentRole

# ------------------------------------------------------------------ markers
# Starting candidates from SPEC 7.1; revised against real data in docs/SEGMENT_RULES.md.
# Bump by hand whenever the segmentation rules change (build-index rebuilds when it differs).
SEGMENT_RULES_VERSION = 4

PARTY_MARKERS = [
    "上訴人主張", "被上訴人主張", "本件上訴人主張", "被上訴人則以", "上訴人則以",
    "原告主張", "被告則以", "再抗告人主張", "抗告意旨", "上訴意旨", "上訴論旨",
]
LOWER_MARKERS = ["原審", "原法院", "原判決", "第一審"]
# SPEC_V5 S1: 判決中以「本件原審…」開頭的段落（只用在判決；裁定中這樣用會讓後面本院的段落被沿用成原審）
LOWER_MARKERS_CASE = ["本件原審", "本件原法院", "本件原判決", "本件第一審"]
# SPEC_V5 S3: 判決中，最高法院段落之後的「上訴論旨／上訴意旨」段落是本院的收尾（433 份判決中 51 段全部如此）
COURT_RECAP_MARKERS = ("上訴論旨", "上訴意旨")
SUPREME_MARKERS = ["本院", "按", "惟按", "惟查", "查", "經核", "據上論結"]

_ENUM = re.compile(
    # -: private-use glyphs the open data uses for some ordinal markers (e.g. U+F6AE)
    r"^[ \t　]*(?:[一二三四五六七八九十]+、|[㈠-㈩]|[⒈-⒛]|[①-⑳]|[-]|"
    r"（[一二三四五六七八九十0-9]+）|\([一二三四五六七八九十0-9]+\)|[0-9]{1,2}[、.．](?![0-9]))\s*")
_HEADINGS = {"主文": "main", "理由": "reason", "事實及理由": "reason",
             "事實與理由": "reason", "事實": "reason", "事實理由": "reason"}
_DATE_LINE = re.compile(r"中華民國[0-9０-９]+年[0-9０-９]+月[0-9０-９]+日")
_TERMINAL = "。；："
_CLOSERS = "）)」』 "
# In flush-left layouts, a line right after a sentence end that opens with one of these
# is treated as a new paragraph even if the previous line was nearly full width.
_STRONG_STARTS = ("據上論結", "惟按", "惟查", "本院", "經核")
# Generic party-statement clause, e.g. "本件被上訴人主張：" / "上訴人林某則以：" (added after
# validating on real data; checked after the explicit markers).
_PARTY_CLAUSE = re.compile(r"^[^，。：；]{1,40}?(?:主張|則以|辯稱|抗辯|陳稱|略以)")
_LEAD_JUNK = re.compile(r"^[\s　​﻿]+")
# 切段規則第 4 版 S6：判決中，一段當事人陳述裡接著寫對方的抗辯或原審的理由時，從句號後切開
# （3,030 份文件中 10 段／10 份，全部是真正的分界）。
_INLINE_TURN = re.compile(
    r"。(?=(?:本件)?(?:被上訴人|上訴人)[^，。：；]{0,20}?(?:則以|辯稱|抗辯|略以)[：:，,]"
    r"|(?:而)?原(?:審|法院)[^。：]{0,80}?(?:無非以|係以|略以|則以|以)[：:])")
# SPEC_V3 H1. 原審理由的結尾句。用在「段落去掉頭尾空白後的最後 45 個字」上。
_LOWER_END = re.compile(r"等[詞語情][，,]?資?為其(?:判斷|論斷|心證)之基礎。?$")
# 同一句型出現在段落中間（後面還有文字）。
_LOWER_END_MID = re.compile(r"等[詞語情][，,]?資?為其(?:判斷|論斷|心證)之基礎。")


def _ends_lower(paragraph: str) -> bool:
    return bool(_LOWER_END.search(paragraph.strip()[-45:]))


def _split_lower_end(paras: list[str]) -> list[str]:
    """H1 rule 1: split a paragraph right after a mid-paragraph 結尾句 (first match only)."""
    out: list[str] = []
    for p in paras:
        m = _LOWER_END_MID.search(p)
        if m and p[m.end():].strip():
            out += [p[:m.end()], p[m.end():].strip()]
        else:
            out.append(p)
    return out


def _split_inline_turns(paras: list[str]) -> list[str]:
    """S6 (判決 only): split a party paragraph where the other side's reply or the lower court's reasoning begins."""
    out: list[str] = []
    for p in paras:
        role, _ = role_of(p, judgment=True)
        cuts = [m.start() + 1 for m in _INLINE_TURN.finditer(p)] if role == SegmentRole.PARTY_CLAIM else []
        for a, b in zip([0] + cuts, cuts + [len(p)]):
            if p[a:b].strip():
                out.append(p[a:b].strip())
    return out


def _backfill_lower(reason: list["Segment"], stop: int | None = None) -> None:
    """H1 rule 3: from the first LOWER_MARKERS paragraph of each round up to its 結尾句 -> LOWER_COURT.
    `stop`: index of the court's 「本院」 heading; nothing from there on is backfilled (rule S5)."""
    prev = -1
    for i, s in enumerate(reason):
        if stop is not None and i >= stop:
            break
        if not _ends_lower(s.text):
            continue
        a = next((k for k in range(prev + 1, i + 1) if reason[k].marker in LOWER_MARKERS + LOWER_MARKERS_CASE), None)
        if a is not None:
            for k in range(a, i + 1):
                reason[k].role = SegmentRole.LOWER_COURT
        prev = i


@dataclass
class Segment:
    index: int
    role: SegmentRole
    text: str
    part: str          # "header" | "main" | "reason" | "footer"
    marker: str | None  # opening marker that decided the role (None = carried over)


def _squash(s: str) -> str:
    return re.sub(r"[\s　]", "", s)


def _indent(line: str) -> int:
    lead = line[: len(line) - len(line.lstrip(" 　"))]
    return lead.count(" ") + 2 * lead.count("　")


def role_of(paragraph: str, judgment: bool = False) -> tuple[SegmentRole | None, str | None]:
    """Role decided by the paragraph's opening marker; (None, None) if no marker."""
    body = _LEAD_JUNK.sub("", _ENUM.sub("", paragraph, count=1))
    for markers, role in ((PARTY_MARKERS, SegmentRole.PARTY_CLAIM),
                          (LOWER_MARKERS + (LOWER_MARKERS_CASE if judgment else []), SegmentRole.LOWER_COURT),
                          (SUPREME_MARKERS, SegmentRole.SUPREME_COURT)):
        for mk in sorted(markers, key=len, reverse=True):
            if body.startswith(mk):
                return role, mk
    if _PARTY_CLAUSE.match(body):
        return SegmentRole.PARTY_CLAIM, "(當事人陳述句)"
    return None, None


def _split_parts(lines: list[str]):
    """-> (header, main, reason, footer) line lists."""
    header, main, reason, footer = [], [], [], []
    cur = header
    seen_main = False
    for ln in lines:
        s = _squash(ln)
        kind = _HEADINGS.get(s)
        if kind == "main" and not seen_main:
            seen_main = True
            cur = main
            continue
        if kind == "reason" and seen_main and cur is main:
            cur = reason
            continue
        if cur is not header and cur is not footer and _DATE_LINE.fullmatch(s):
            cur = footer
        cur.append(ln)
    return header, main, reason, footer


def _reflow(lines: list[str]) -> list[str]:
    """Join hard-wrapped lines into logical paragraphs."""
    lines = [ln.rstrip() for ln in lines if ln.strip()]
    if not lines:
        return []
    lens = sorted(len(ln.strip()) for ln in lines)
    width = lens[int(len(lens) * 0.9)] if lens else 0
    indented_style = sum(1 for ln in lines if _indent(ln) >= 4 and not _ENUM.match(ln)) >= 3
    paras: list[str] = []
    prev = ""
    for ln in lines:
        text = ln.strip()
        ends = prev.rstrip(_CLOSERS)[-1:] in tuple(_TERMINAL) if prev else True
        new = not paras or (bool(_ENUM.match(ln)) and ends)
        if not new and prev and prev[-1] in _TERMINAL:
            if indented_style:
                new = _indent(ln) < 4
            else:
                new = len(prev) < width * 0.8 or text.startswith(_STRONG_STARTS)
        if new:
            paras.append(text)
        else:
            paras[-1] += text
        prev = text
    return paras


def segment(full_text: str) -> list[Segment]:
    lines = full_text.replace("\r", "").split("\n")
    header, main, reason, footer = _split_parts(lines)
    segs: list[Segment] = []

    def add(role, text, part, marker=None):
        segs.append(Segment(len(segs), role, text, part, marker))

    if any(ln.strip() for ln in header):
        add(SegmentRole.UNKNOWN, " ".join(ln.strip() for ln in header if ln.strip()), "header")
    for p in _reflow(main):
        add(SegmentRole.MAIN_TEXT, p, "main")
    # A 裁定's reasoning is the court's own; unlike a 判決 it does not recount the parties'
    # and lower court's positions under unmarked paragraphs (validated: see SEGMENT_RULES.md).
    first_line = next((ln for ln in lines if ln.strip()), "")
    state = SegmentRole.SUPREME_COURT if "裁定" in first_line else SegmentRole.UNKNOWN
    is_ruling = "裁定" in first_line
    seen_supreme = seen_heading = False                          # SPEC_V5 S3, S4
    heading_at = None
    first_reason = len(segs)
    paras = _split_lower_end(_reflow(reason))                    # H1 rule 1
    if not is_ruling:
        paras = _split_inline_turns(paras)                       # S6
    for p in paras:
        role, marker = role_of(p, judgment=not is_ruling)        # SPEC_V5 S1
        if role == SegmentRole.PARTY_CLAIM and not is_ruling and (
                (seen_supreme and marker in COURT_RECAP_MARKERS)  # S3
                or seen_heading):                                 # S4
            role = SegmentRole.SUPREME_COURT
        if role == SegmentRole.LOWER_COURT and not is_ruling and seen_heading:
            role = SegmentRole.SUPREME_COURT                     # S5
        if role is not None:
            state = role
        if state == SegmentRole.SUPREME_COURT:
            seen_supreme = True
        if marker == "本院" and not seen_heading:
            seen_heading = True
            heading_at = len(segs) - first_reason
        add(state, p, "reason", marker)
        if _ends_lower(p):                                       # H1 rule 2
            state = SegmentRole.SUPREME_COURT
    _backfill_lower(segs[first_reason:], heading_at)             # H1 rule 3 (stops at the heading: S5)
    if any(ln.strip() for ln in footer):
        add(SegmentRole.UNKNOWN, " ".join(ln.strip() for ln in footer if ln.strip()), "footer")
    return segs


# ------------------------------------------------------------------ samples
def sample_judgments(con: sqlite3.Connection, n: int = 20, seed: int = 42, kind: str = "判決"):
    rows = con.execute("SELECT jid, full_text FROM judgments WHERE doc_kind=? ORDER BY jid", (kind,)).fetchall()
    return random.Random(seed).sample(rows, min(n, len(rows)))


def write_samples(con: sqlite3.Connection, out_dir: Path, n: int = 20, seed: int = 42, kind: str = "判決") -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = ["# 切段樣本摘要（seed=%d）" % seed, "",
               "| JID | 段數 | 理由段 | 理由段 UNKNOWN |", "|---|---|---|---|"]
    for jid, text in sample_judgments(con, n, seed, kind):
        segs = segment(text)
        body = [s for s in segs if s.part == "reason"]
        unk = [s for s in body if s.role == SegmentRole.UNKNOWN]
        summary.append(f"| {jid} | {len(segs)} | {len(body)} | {len(unk)} |")
        lines = [f"# {jid}", ""]
        for s in segs:
            t = s.text if len(s.text) <= 160 else s.text[:120] + f"……（共{len(s.text)}字）……" + s.text[-20:]
            lines.append(f"[{s.index:02d}] {s.role.value:<13} ({s.part}) "
                         f"{'«' + s.marker + '»' if s.marker else '-'}\n     {t}")
        (out_dir / (jid.replace(",", "_") + ".txt")).write_text("\n".join(lines), encoding="utf-8")
    (out_dir / "_summary.md").write_text("\n".join(summary) + "\n", encoding="utf-8")


if __name__ == "__main__":
    from .db import DEFAULT_DB
    import sys
    ruling = "--ruling" in sys.argv
    write_samples(sqlite3.connect(DEFAULT_DB), Path("docs/segment_samples_ruling" if ruling else "docs/segment_samples"),
                  kind="裁定" if ruling else "判決")
