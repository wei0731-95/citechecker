"""Data for the judgment page (SPEC_V4 Phase W): main text, speaker-labelled paragraphs, issue table."""
import os
import sqlite3

from .court_rules import OUTCOME_BASIS, OUTCOME_TEXT, court_stance, is_closing, outcome
from .index import segments_of
from .issues import CELLS, FAVORS_LABEL, ISSUES_PROMPT_VERSION, load_issues, sentences
from .lookup import NOT_FOUND_MESSAGE, Found  # noqa: F401  (NOT_FOUND_MESSAGE re-exported)
from .sides import SPEAKER_LABEL, Speaker, numbered_reason

STATUS_MESSAGE = {
    "failed": "這份裁判的爭點整理沒有成功。可以再試一次，或直接閱讀下方原文。",
    "too_long": "這份裁判太長，本工具沒有整理爭點，請直接閱讀下方原文。",
}
BUTTON_RETRY = "再試一次（會再呼叫一次 AI 服務）"
BUTTON_REFRESH = "用目前的設定重新整理（會呼叫 AI 服務）"
STALE_MESSAGE = "這份整理是用 {model}（issues_prompt 第 {v} 版）產生的，與目前的設定不同。"
DROPPED_MESSAGE = "另有 {n} 個爭點的整理與原文對不上，沒有顯示。"
RULING_MESSAGE = "這是裁定，通常只有最高法院的理由，不提供爭點對照。"
AI_NOTE = "爭點對照表由 AI 依裁判原文整理，可能有遺漏或誤讀；每一格都附原文，請以原文為準。"
BUTTON_TEXT = "用 AI 整理爭點（會把這份裁判的理由傳送到外部 AI 服務；裁判書是公開資料，不含您的書狀）"
BUTTON_BUSY = "整理中，大約需要半分鐘，請不要關閉頁面"
EMPTY_CELL = "（未表示意見）"
TAG_CONTESTED = "雙方爭執"
TAG_DISAGREE = "本院不採原審見解"
COLUMNS = ("上訴人主張", "被上訴人主張", "原審見解", "最高法院見解", "結果")
VS_TEXT = {"AGREE": "維持原審", "DISAGREE": "不採原審", "NOT_ADDRESSED": "未論及"}
FAVORS_TEXT = {"APPELLANT": "上訴人", "APPELLEE": "被上訴人", "NONE": "—"}
STANCE_CHECK = "規則檢查：本院原文用語「{phrase}」看起來是「{lex}」，與表中的「{ai}」不同，請對照原文。"
MISSED_TITLE = "規則檢查：下列本院的評價句沒有對應到上表任何一個爭點，表中可能漏了爭點，請對照原文。"
MISSED_MAX = 6
SPEAKER_CLASS = {
    Speaker.APPELLANT: "appellant", Speaker.APPELLEE: "appellee", Speaker.PARTY_UNKNOWN: "party",
    Speaker.LOWER_COURT: "lower", Speaker.SUPREME_COURT: "supreme", Speaker.MAIN_TEXT: "main", Speaker.OTHER: "other",
}


def _date(d: str | None) -> str:
    d = (d or "").strip()
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 and d.isdigit() else d


def build_view(con: sqlite3.Connection, f: Found) -> dict:
    row = con.execute("SELECT pdf_url, title FROM judgments WHERE jid=?", (f.jid,)).fetchone()
    segs = segments_of(con, f.jid)
    rows = numbered_reason(segs)
    paras = {s.index: {"idx": s.index, "n": n, "label": SPEAKER_LABEL[sp], "cls": SPEAKER_CLASS[sp], "text": s.text}
             for n, sp, s in rows}
    is_judgment = f.doc_kind == "判決"
    stored = load_issues(con, f.jid) if is_judgment else None
    status = stored["status"] if stored else None
    table = None
    missed = []
    plaintiff = None
    dropped_message = None
    stale_message = None
    if stored and status == "ok":
        env_model = os.environ.get("CITECHECK_MODEL")                 # SPEC_V5 U3
        if stored["prompt_version"] != ISSUES_PROMPT_VERSION or (env_model and env_model != stored["model"]):
            stale_message = STALE_MESSAGE.format(model=stored["model"] or "（未記錄模型）", v=stored["prompt_version"])
        res = stored["result"]
        favors_label = FAVORS_LABEL.get(stored["prompt_version"], FAVORS_LABEL[ISSUES_PROMPT_VERSION])
        plaintiff = res.get("plaintiff")
        if res.get("dropped_count", 0) > 0:
            dropped_message = DROPPED_MESSAGE.format(n=res["dropped_count"])
        table = []
        for it in res["issues"]:
            cells = [None if it[k] is None else _cell(it[k], paras) for k in CELLS]
            tags = []
            if it["appellant"] and it["appellee"]:
                tags.append(TAG_CONTESTED)
            if it["supreme_vs_lower"] == "DISAGREE":
                tags.append(TAG_DISAGREE)
            notes = list(it.get("notes", []))
            check = _stance_check(it, paras)
            if check:
                notes.append(check)
            table.append({"title": it["title"], "cells": cells, "tags": tags, "notes": notes,
                          "vs": VS_TEXT[it["supreme_vs_lower"]], "favors": FAVORS_TEXT[it["favors"]],
                          "favors_label": favors_label})
        missed = _missed(res["issues"], rows)
    # at most one POST form on the page: first run, retry after a failure, or refresh of an out-of-date result
    if not is_judgment or status == "too_long":
        button = None
    elif status == "failed":
        button = BUTTON_RETRY
    elif status == "ok":
        button = BUTTON_REFRESH if stale_message else None
    else:
        button = BUTTON_TEXT
    suffix = {"APPELLANT": ("（第一審原告）", "（第一審被告）"), "APPELLEE": ("（第一審被告）", "（第一審原告）")}.get(plaintiff)
    columns = list(COLUMNS)
    if suffix:
        columns[0] += suffix[0]
        columns[1] += suffix[1]
    main = "\n".join(s.text for s in segs if s.part == "main")
    kind = outcome(main) if is_judgment else None
    return {
        "found": f, "pdf_url": row[0] if row else None, "date": _date(f.date),
        "main": main, "outcome": OUTCOME_TEXT.get(kind), "outcome_basis": OUTCOME_BASIS,
        "missed": missed, "missed_title": MISSED_TITLE,
        "paras": [paras[k] for k in sorted(paras)], "is_judgment": is_judgment,
        "status": status, "status_message": STATUS_MESSAGE.get(status), "table": table, "columns": columns,
        "model": stored["model"] if stored else None, "prompt_version": ISSUES_PROMPT_VERSION,
        "has_segments": bool(segs), "post_button": button, "stale_message": stale_message, "dropped_message": dropped_message, "ruling_message": RULING_MESSAGE,
    }


# ------------------------------------------------------------------ helpers (prompt v2 quotes, rule checks)
def _cell(c: dict, paras: dict) -> dict:
    """Summary, the quoted sentences (prompt v2), and each cited paragraph cut into pieces with the quoted
    sentences marked. A v1 cell has no quotes: whole paragraphs only."""
    quoted: dict[int, set[int]] = {}
    for i, t in c.get("quotes", []):
        quoted.setdefault(i, set()).add(t)
    shown = []
    for i in c["paras"]:
        if i not in paras:
            continue
        sents = sentences(paras[i]["text"])
        marks = quoted.get(i, set())
        shown.append({**paras[i], "pieces": [{"text": t, "mark": k in marks} for k, t in enumerate(sents, 1)]
                      if marks else [{"text": paras[i]["text"], "mark": False}]})
    quotes = []
    for i, t in c.get("quotes", []):
        sents = sentences(paras[i]["text"]) if i in paras else []
        if 1 <= t <= len(sents):
            quotes.append({"text": sents[t - 1], "n": paras[i]["n"], "idx": i})
    return {"summary": c["summary"], "quotes": quotes, "paras": shown}


def _evidence(cell: dict | None, paras: dict) -> list[str]:
    """The 本院 sentences an issue row rests on: its quotes (v2) or all sentences of its paragraphs (v1)."""
    if not cell:
        return []
    if cell.get("quotes"):
        out = []
        for i, t in cell["quotes"]:
            sents = sentences(paras[i]["text"]) if i in paras else []
            if 1 <= t <= len(sents):
                out.append(sents[t - 1])
        return out
    return [t for i in cell["paras"] if i in paras for t in sentences(paras[i]["text"])]


def _stance_check(it: dict, paras: dict) -> str | None:
    """A warning when every evaluative phrase in the row's 本院 sentences points one way and the AI said otherwise."""
    found = [st for st in (court_stance(t) for t in _evidence(it.get("supreme_court"), paras)) if st]
    kinds = {k for k, _ in found}
    if len(kinds) != 1:
        return None
    lex, phrase = found[0]
    ai = it["supreme_vs_lower"]
    # only a direct contradiction: with paragraph-level citations (v1) a 本院 paragraph often evaluates several
    # issues, so NOT_ADDRESSED next to an evaluative phrase was a false alarm in 5 of 5 cases on the 20 samples
    if ai not in ("AGREE", "DISAGREE") or ai == lex:
        return None
    return STANCE_CHECK.format(phrase=phrase, lex=VS_TEXT[lex], ai=VS_TEXT[ai])


def _missed(issues: list[dict], rows) -> list[dict]:
    """本院 evaluative sentences in paragraphs that no issue row cites as 最高法院見解 (closing lines excluded)."""
    cited = {i for it in issues if it.get("supreme_court") for i in it["supreme_court"]["paras"]}
    out = []
    for n, sp, seg in rows:
        if sp != Speaker.SUPREME_COURT or seg.index in cited:
            continue
        for t in sentences(seg.text):
            st = court_stance(t)
            if st and not is_closing(t):
                out.append({"text": t, "n": n, "idx": seg.index, "stance": VS_TEXT[st[0]]})
    return out[:MISSED_MAX]
