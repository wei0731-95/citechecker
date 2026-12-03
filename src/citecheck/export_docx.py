"""SPEC_V6 Phase 6.2: the brief as a Word file with one Word comment per citation.

python-docx 1.2 supports real comments (Document.add_comment), so no highlight fallback is needed.
Uploaded .docx: comments are added to the original file, keeping its formatting.
Pasted text: a new document, one paragraph per line.
"""
from __future__ import annotations

import io
from copy import deepcopy

import docx
from docx.text.run import Run

from .models import Report

AUTHOR, INITIALS = "CiteCheck", "CC"


def docx_text(data: bytes) -> str:
    """The text the web page and `check` see for a .docx (paragraphs joined by newlines)."""
    return "\n".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs)


def _split(run: Run, k: int, paragraph) -> tuple[Run, Run]:
    """Split a run after k characters; both halves keep the run's formatting."""
    text = run.text
    new = deepcopy(run._r)
    run._r.addnext(new)
    right = Run(new, paragraph)
    run.text, right.text = text[:k], text[k:]
    return run, right


def _runs_for(paragraph, a: int, b: int) -> list[Run]:
    """Runs covering characters [a, b) of the paragraph, splitting runs at a and b."""
    runs = list(paragraph.runs)
    if not runs:
        return []
    if "".join(r.text for r in runs) != paragraph.text:      # hyperlinks or fields: whole paragraph
        return runs
    out, pos = [], 0
    for r in runs:
        t = r.text
        s, e = pos, pos + len(t)
        pos = e
        if not t or e <= a or s >= b:
            continue
        cur, cs = r, s
        if cs < a:
            _, cur = _split(cur, a - cs, paragraph)
            cs = a
        if e > b:
            cur, _ = _split(cur, b - cs, paragraph)
        out.append(cur)
    return out


def comment_text(c) -> str:
    from .report import ID_ONLY_LABEL, LEVEL_LABEL, describe, quote_note  # noqa: F401
    from .models import JudgmentStatus, L2Label
    level, explanation, notes = describe(c)
    label = LEVEL_LABEL[level]
    if (getattr(c, "type", "") == "JUDGMENT" and c.status == JudgmentStatus.FOUND
            and c.l2_label == L2Label.NOT_RUN and level == "unknown"):
        label = ID_ONLY_LABEL
    lines = [f"【{label}】{explanation}", *notes]
    url = getattr(c, "article_url", None) or getattr(c, "pdf_url", None) or getattr(c, "law_url", None)
    if url:
        lines.append(f"原文：{url}")
    return "\n".join(lines)


def build_docx(report: Report, source: bytes | None = None) -> bytes:
    text = report.original_text or report.normalized_text
    if source is not None:
        doc = docx.Document(io.BytesIO(source))
        if docx_text(source) != text:
            raise ValueError("上傳的檔案內容與報告不一致")
    else:
        doc = docx.Document()
        for line in text.split("\n"):
            doc.add_paragraph(line)
    paragraphs = doc.paragraphs
    starts, pos = [], 0
    for p in paragraphs:
        starts.append(pos)
        pos += len(p.text) + 1
    use_orig = bool(report.original_text)
    items = sorted([*report.statutes, *report.judgments, *report.other_authorities],
                   key=lambda c: ((c.original_span or c.span).start if use_orig else c.span.start))
    for c in items:
        sp = c.original_span if (use_orig and c.original_span) else c.span
        pi = max(i for i, s in enumerate(starts) if s <= sp.start)
        p = paragraphs[pi]
        a = sp.start - starts[pi]
        b = min(sp.end - starts[pi], len(p.text))
        runs = _runs_for(p, a, b) if b > a else []
        if not runs:
            runs = list(p.runs) or [p.add_run("")]
        doc.add_comment(runs, text=comment_text(c), author=AUTHOR, initials=INITIALS)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
