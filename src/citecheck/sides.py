"""Which party said it: rule-based speaker labels for a judgment's 理由 paragraphs (SPEC_V4 Phase P). No LLM.

A 最高法院 judgment only ever calls the parties 上訴人 / 被上訴人. The existing segmentation already
tags a paragraph as PARTY_CLAIM; here the subject in front of 「主張／則以／辯稱…」 decides which one.
"""
from enum import Enum

from .models import SegmentRole
from .segment import _ENUM, _LEAD_JUNK, Segment


class Speaker(str, Enum):
    APPELLANT = "APPELLANT"          # 上訴人
    APPELLEE = "APPELLEE"            # 被上訴人
    PARTY_UNKNOWN = "PARTY_UNKNOWN"  # 當事人，無法判別哪一方
    LOWER_COURT = "LOWER_COURT"
    SUPREME_COURT = "SUPREME_COURT"
    MAIN_TEXT = "MAIN_TEXT"
    OTHER = "OTHER"                  # header、footer、UNKNOWN


SPEAKER_LABEL = {
    Speaker.APPELLANT: "上訴人", Speaker.APPELLEE: "被上訴人", Speaker.PARTY_UNKNOWN: "當事人",
    Speaker.LOWER_COURT: "原審", Speaker.SUPREME_COURT: "本院", Speaker.MAIN_TEXT: "主文", Speaker.OTHER: "其他",
}

PARTY_SPEAKERS = (Speaker.APPELLANT, Speaker.APPELLEE, Speaker.PARTY_UNKNOWN)

_CLAUSE_KEYS = ("主張", "則以", "辯稱", "抗辯", "陳稱", "略以", "意旨", "論旨")
_REPLY_KEYS = ("則以", "辯稱", "抗辯")

_DIRECT = {
    SegmentRole.LOWER_COURT: Speaker.LOWER_COURT,
    SegmentRole.SUPREME_COURT: Speaker.SUPREME_COURT,
    SegmentRole.MAIN_TEXT: Speaker.MAIN_TEXT,
}


def _lead(text: str) -> str:
    """First 40 characters after the paragraph number."""
    return _LEAD_JUNK.sub("", _ENUM.sub("", text, count=1))[:40]


def _clause(text: str) -> tuple[str, str | None]:
    """(subject, keyword): the part before the first clause keyword, and that keyword (None if absent)."""
    lead = _lead(text)
    best = None
    for k in _CLAUSE_KEYS:
        i = lead.find(k)
        if i >= 0 and (best is None or i < best[0]):
            best = (i, k)
    if best is None:
        return lead, None
    return lead[:best[0]], best[1]


def _party_speaker(text: str) -> Speaker:
    subject, _ = _clause(text)
    lead = _lead(text)
    if "被上訴人" in subject:                       # 先判斷「被上訴人」，它含有「上訴人」三個字
        return Speaker.APPELLEE
    if "上訴人" in subject or lead.startswith(("上訴意旨", "上訴論旨")):
        return Speaker.APPELLANT
    return Speaker.PARTY_UNKNOWN


def speaker_of(seg: Segment) -> Speaker:
    """One paragraph on its own. An unmarked party paragraph cannot be decided alone -> PARTY_UNKNOWN
    (use speakers_of for the carry-over rule)."""
    if seg.role != SegmentRole.PARTY_CLAIM:
        return _DIRECT.get(seg.role, Speaker.OTHER)
    if seg.part != "reason":
        return Speaker.OTHER
    return _party_speaker(seg.text) if seg.marker else Speaker.PARTY_UNKNOWN


def speakers_of(segments: list[Segment]) -> list[Speaker]:
    """Speaker of every segment; an unmarked party paragraph keeps the previous party paragraph's speaker."""
    out: list[Speaker] = []
    last = Speaker.PARTY_UNKNOWN
    for s in segments:
        if s.role == SegmentRole.PARTY_CLAIM and s.part == "reason":
            sp = _party_speaker(s.text) if s.marker else last
            last = sp
        else:
            sp = speaker_of(s)
        out.append(sp)
    return out


def plaintiff_by_rule(segments: list[Segment]) -> Speaker | None:
    """APPELLANT | APPELLEE | None. The first marked party paragraph is a 主張, and the next party paragraph by
    a different speaker is a 則以／辯稱／抗辯 -> the first speaker filed the suit."""
    sps = speakers_of(segments)
    marked = [(s, sp) for s, sp in zip(segments, sps) if sp in PARTY_SPEAKERS and s.marker]
    if not marked:
        return None
    first, first_sp = marked[0]
    if _clause(first.text)[1] != "主張" or first_sp == Speaker.PARTY_UNKNOWN:
        return None
    for s, sp in marked[1:]:
        if sp != first_sp:
            return first_sp if _clause(s.text)[1] in _REPLY_KEYS else None
    return None


def numbered_reason(segments: list[Segment]) -> list[tuple[int, Speaker, Segment]]:
    """理由 paragraphs as (number from 1, speaker, segment). The number is not segments.idx."""
    sps = speakers_of(segments)
    rows = [(s, sp) for s, sp in zip(segments, sps) if s.part == "reason"]
    return [(i, sp, s) for i, (s, sp) in enumerate(rows, 1)]
