"""Data for the judgment page (SPEC_V4 Phase W): main text, speaker-labelled paragraphs, issue table."""
import os
import sqlite3

from .index import segments_of
from .issues import CELLS, ISSUES_PROMPT_VERSION, load_issues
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
    plaintiff = None
    dropped_message = None
    stale_message = None
    if stored and status == "ok":
        env_model = os.environ.get("CITECHECK_MODEL")                 # SPEC_V5 U3
        if stored["prompt_version"] != ISSUES_PROMPT_VERSION or (env_model and env_model != stored["model"]):
            stale_message = STALE_MESSAGE.format(model=stored["model"] or "（未記錄模型）", v=stored["prompt_version"])
        res = stored["result"]
        plaintiff = res.get("plaintiff")
        if res.get("dropped_count", 0) > 0:
            dropped_message = DROPPED_MESSAGE.format(n=res["dropped_count"])
        table = []
        for it in res["issues"]:
            cells = []
            for k in CELLS:
                c = it[k]
                cells.append(None if c is None else {
                    "summary": c["summary"], "paras": [paras[i] for i in c["paras"] if i in paras]})
            tags = []
            if it["appellant"] and it["appellee"]:
                tags.append(TAG_CONTESTED)
            if it["supreme_vs_lower"] == "DISAGREE":
                tags.append(TAG_DISAGREE)
            table.append({"title": it["title"], "cells": cells, "tags": tags, "notes": it.get("notes", []),
                          "vs": VS_TEXT[it["supreme_vs_lower"]], "favors": FAVORS_TEXT[it["favors"]]})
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
    return {
        "found": f, "pdf_url": row[0] if row else None, "date": _date(f.date),
        "main": "\n".join(s.text for s in segs if s.part == "main"),
        "paras": [paras[k] for k in sorted(paras)], "is_judgment": is_judgment,
        "status": status, "status_message": STATUS_MESSAGE.get(status), "table": table, "columns": columns,
        "model": stored["model"] if stored else None, "prompt_version": ISSUES_PROMPT_VERSION,
        "has_segments": bool(segs), "post_button": button, "stale_message": stale_message, "dropped_message": dropped_message, "ruling_message": RULING_MESSAGE,
    }
