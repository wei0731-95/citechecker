"""Report building, JSON and HTML output."""
import os
import sqlite3
import re
import time
from datetime import date, datetime
from pathlib import Path

from .db import SCHEMA_VERSION
from .extract import Lexicon, extract_full
from .models import (DataCoverage, JudgmentCitation, JudgmentStatus, L2Label, OtherAuthority, QuoteStatus, Report,
                     RunStats, Span)
from .quote_check import apply_quote_checks, diff_pieces
from .normalize import normalize_with_map
from .judge import api_calls_of
from .prep import PREP_PROMPT_VERSION
from .segment import SEGMENT_RULES_VERSION
from .statute_check import STATUTE_PROMPT_VERSION, apply_statute_l2
from .verify import ARTICLE_URL, covered_years, imported_months, verify_judgment, verify_statute  # noqa: F401


def read_brief(path: Path) -> str:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".txt":
        return path.read_text(encoding="utf-8-sig")
    if suffix == ".docx":
        import docx  # python-docx
        return "\n".join(p.text for p in docx.Document(str(path)).paragraphs)
    raise ValueError(f"不支援的檔案格式：{suffix}（僅支援 .txt、.docx）")


def data_coverage(con: sqlite3.Connection) -> DataCoverage:
    meta = dict(con.execute("SELECT key, value FROM meta").fetchall())

    def to_int(v):
        return int(v) if v else None

    return DataCoverage(
        laws_update_date=meta.get("laws_update_date") or None,
        judgment_year_min=to_int(meta.get("year_min")),
        judgment_year_max=to_int(meta.get("year_max")),
        judgment_date_min=meta.get("date_min") or None,
        judgment_date_max=meta.get("date_max") or None,
        judgment_count=con.execute("SELECT COUNT(*) FROM judgments").fetchone()[0],
        months_imported=imported_months(con),
        covered_years=sorted(covered_years(imported_months(con))),
    )


def build_report(raw_text: str, input_file: str, con: sqlite3.Connection, lex: Lexicon,
                 client=None) -> Report:
    """client=None -> L1 only (every l2_label is NOT_RUN)."""
    t0 = time.monotonic()
    text, ranges = normalize_with_map(raw_text)
    ex = extract_full(text, lex)
    statutes, judgments, warnings = ex.statutes, ex.judgments, ex.warnings

    def orig(span: Span) -> Span:
        return Span(start=ranges[span.start][0], end=ranges[span.end - 1][1])

    for c in (*statutes, *judgments, *ex.other_authorities, *ex.unrecognized):
        c.original_span = orig(c.span)
    statutes = [verify_statute(s, con) for s in statutes]
    judgments = [verify_judgment(j, con, lex) for j in judgments]
    apply_quote_checks(statutes, judgments, con)
    stats = RunStats()
    originals: dict[int, str] = {}
    from .llm import tokens_of
    tokens_before = tokens_of(client) if client is not None else (0, 0)   # the client may be reused
    if client is not None:                     # SPEC_V6 6.3: only the text sent out is masked
        from .redact import redact_claims
        originals, stats.redacted = redact_claims([*statutes, *judgments])
    try:
        if client is None:
            for j in judgments:
                j.l2_label = L2Label.NOT_RUN
        else:
            from .judge import apply_l2
            apply_l2(judgments, con, client, stats)
            from .suggest import apply_suggestions
            apply_suggestions(judgments, con, client, stats)
        apply_statute_l2(statutes, client, stats)
    finally:
        from .redact import restore_claims
        restore_claims([*statutes, *judgments], originals)
    stats.api_calls = api_calls_of(client) if client is not None else 0
    stats.cache_hits = getattr(client, "cache_hits", 0) if client is not None else 0
    if client is not None:
        stats.llm_errors = getattr(client, "llm_errors", 0)
        stats.llm_error_message = getattr(client, "llm_error_message", None)
        t_in, t_out = tokens_of(client)
        stats.input_tokens, stats.output_tokens = t_in - tokens_before[0], t_out - tokens_before[1]
        stats.cost_usd = estimate_cost(stats.input_tokens, stats.output_tokens)
    stats.seconds = round(time.monotonic() - t0, 2)
    return Report(input_file=input_file, generated_at=datetime.now().astimezone().isoformat(),
                  data_coverage=data_coverage(con), normalized_text=text,
                  statutes=statutes, judgments=judgments, warnings=warnings, original_text=raw_text,
                  other_authorities=ex.other_authorities, unrecognized=ex.unrecognized,
                  llm_model=(os.environ.get("CITECHECK_MODEL") or getattr(getattr(client, "inner", client), "model", None)) if client is not None else None,
                  versions={"segment_rules": SEGMENT_RULES_VERSION, "prep_prompt": PREP_PROMPT_VERSION,
                            "statute_prompt": STATUTE_PROMPT_VERSION, "schema": SCHEMA_VERSION}, stats=stats)


def write_json(report: Report, out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / "report.json"
    p.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return p


# --------------------------------------------------------------------- HTML (SPEC_V2 section 11)
HEADER_STATEMENT = ("本工具只檢查書狀中引用的法條與最高法院民事裁判是否查得到、內容是否對得上，"
                    "不檢查書狀的主張有沒有道理，也不能取代律師。本工具標示為綠色的引用，仍請自行點連結核對原文。")
DISCLAIMER = "本工具僅提供引用查核輔助，不構成法律意見。"
SOURCES_LINE = "法規資料來源：全國法規資料庫；裁判資料來源：司法院開放資料。"
STALE_LAWS_LINE = "法規資料已超過 90 天沒有更新，近期修正的條文可能沒有反映。"
LAW_LINK_TEXT = "在全國法規資料庫看這部法規"
ARTICLE_LINK_TEXT = "在全國法規資料庫看這一條"
JUDGMENT_LINK_TEXT = "看這件裁判的各方主張整理"
PDF_LINK_TEXT = "看裁判原文（司法院 PDF）"

# Level (shown as colour AND as a text label): ok green / check red / notice orange / unknown grey.
ID_ONLY_LABEL = "僅確認字號"      # FOUND judgment whose content was not compared (grey, counted as 無法查核)
LEVEL_LABEL = {"ok": "查得到", "check": "請確認", "notice": "請留意", "unknown": "無法查核"}
LEVEL_COLOR = {"ok": "green", "check": "red", "notice": "orange", "unknown": "gray"}
# One-line meaning of each level, shown next to the counts and on the form page (UI aid, SPEC_V3 Phase H).
LEVEL_HELP = {"ok": "資料中查得到，仍請點連結核對原文",
              "check": "查不到，或與裁判論述相反，請優先處理",
              "notice": "查得到，但有需要留意的情形",
              "unknown": "不在本工具範圍，或無法判斷"}
LEVEL_ORDER = ["check", "notice", "unknown", "ok"]     # most urgent first in the overview list
OVERVIEW_TITLE = "各筆引用一覽（依處理優先順序；點選可跳到說明）"
BACK_LINK_TEXT = "← 再查一份書狀"

# All user-facing wording lives here. Never use 「不存在」「偽造」「虛構」「錯誤引用」「建議引用」「應改引」.
ZH = {
    "STATUTE": {
        "LAW_NOT_FOUND": "在法律資料中查不到這部法規的名稱。",
        "ARTICLE_NOT_FOUND": "這部法規存在，但查不到這一條。",
        "PARAGRAPH_NOT_FOUND": "這一條存在，但沒有書狀所寫的這一項。",
        "SUBPARAGRAPH_NOT_FOUND": "這一項存在，但沒有書狀所寫的這一款。",
        "ARTICLE_DELETED": "這一條已經刪除。",
        "LAW_REPEALED": "這部法規已經廢止。",
        "LAW_NAME_UNCERTAIN": "無法確認書狀指的是哪一部法規，請核對法規全名。",
        "LAW_OUT_OF_SCOPE": "本工具未收錄行政命令與地方法規（施行細則、辦法、自治條例等），無法查核。",
        "UNRESOLVED_REF": "這裡只寫了條號，看不出是哪一部法規。",
        "FOUND:NOT_IN_FORCE": "查得到這一條，但全國法規資料庫註明這一條有尚未施行或施行日期另定的情形。"
                              "本工具顯示的條文可能不是目前有效的版本，請點連結確認。",
        "FOUND:MISMATCH": "書狀對這一條的說明，與現行條文對不上。本工具只有現行條文；"
                          "如果書狀引用的是修正前的舊條文，請自行確認。",
        "FOUND:MATCHES": "查得到這一條，書狀對它的說明與現行條文大致相符。",
        "FOUND:NOT_STATED": "查得到這一條。書狀沒有說明條文內容，所以沒有比對。",
        "FOUND:UNCERTAIN": "查得到這一條。本工具無法判斷書狀的說明與條文是否相符，請自行核對。",
        "FOUND:NOT_RUN": "查得到這一條。本工具只確認了條號，沒有比對書狀對條文內容的說明。",
        "FOUND:PRE_AMENDMENT": "書狀引用的是修正前的條文。本工具只有現行條文，沒有比對內容；"
                               "請到全國法規資料庫的「沿革」確認當時的條文。",
    },
    "JUDGMENT": {
        "NOT_FOUND_IN_SCOPE": "在最高法院民事裁判的公開資料中查不到這個字號。請到司法院裁判書系統確認字號是否正確。",
        "NOT_FOUND_CIVIL_ONLY": "在最高法院民事裁判中查不到這個字號。書狀沒有寫明是民事或刑事；如果是刑事裁判，本工具無法查核。",
        "DATA_NOT_COVERED": "本工具的資料沒有涵蓋這個年度，無法查核。",
        "OUT_OF_SCOPE": "本工具只查最高法院民事判決與裁定，這一筆無法查核。",
        "AMBIGUOUS": "這個字號對應到不只一件裁判，無法確定書狀指的是哪一件。",
        "FOUND:COURT_HOLDING": "查得到這件裁判，且裁判中最高法院自己的論述有與書狀說法相符的段落。",
        "FOUND:CONTRADICTED": "這件裁判中最高法院的論述，與書狀的說法相反。",
        "FOUND:PARTY_ARGUMENT": "與書狀說法相符的內容，在這件裁判裡是當事人的主張，不是法院的見解。",
        "FOUND:LOWER_COURT_VIEW": "與書狀說法相符的內容，在這件裁判裡是下級法院的見解。"
                                  "最高法院有沒有接受這個見解，請看下方的主文與裁判原文。",
        "FOUND:NOT_IN_JUDGMENT": "查得到這件裁判，但裁判中找不到與書狀說法對應的內容。",
        "FOUND:UNCERTAIN": "查得到這個字號，但本工具無法判斷內容是否相符，請自行閱讀裁判原文。",
        "FOUND:NOT_RUN": "查得到這個字號。本工具沒有比對裁判內容是否與書狀說法相符。",
    },
    "NOTES": {
        "court_inferred": "書狀沒有寫法院名稱，本工具依字別推定為最高法院。",
        "procedural_dismissal": "這是一件以程序理由駁回的裁定，通常不包含最高法院對法律問題的見解。",
        "latest_year_note": "這個年度的案件可能尚未裁判或尚未公開。",
        "kind_differs": "書狀寫的是「{written}」，但這個字號在資料中是「{found}」。",
        # SPEC_V6 4.1: L1 of a pre-amendment article is judged against the CURRENT law
        "pre_amendment": "書狀引用的是修正前的條文，但本工具只能以現行條文判斷條號是否存在；"
                         "修正前有、後來刪除或改了條號的條文，也會顯示為查不到。請到全國法規資料庫的「沿革」確認。",
        # SPEC_V6 4.3 (to be confirmed by a lawyer, see docs/PROGRESS.md)
        "not_public": "部分裁判（例如依法不公開的家事、少年事件）不在公開資料中，查不到時也可能是這個原因。",
        # SPEC_V6 4.2 (checked against 法院組織法 §57-1 and §115, 2026-12-03; to be confirmed by a lawyer)
        "precedent": "108 年 7 月 4 日起，最高法院判例與決議制度已由大法庭制度取代。依法院組織法第 57 條之 1，"
                     "未停止適用的判例，效力與一般最高法院裁判相同；決議的效力請以最高法院公告為準。"
                     "如以判例、決議作為依據，建議一併引用其原本的裁判字號與近期裁判。",
    },
    "OTHER": "本工具無法查核這一類依據，請自行確認。",
    "ROLE": {
        "MAIN_TEXT": "主文", "PARTY_CLAIM": "當事人主張", "LOWER_COURT": "原審",
        "SUPREME_COURT": "本院（最高法院）", "UNKNOWN": "無法判定",
    },
    "RELATION": {"SUPPORTS": "相符", "CONTRADICTS": "相反", "UNRELATED": "無關"},
    "UNRECOGNIZED_TITLE": "這幾句話看起來有引用，但本工具沒有辨識出來，請自行核對",
    "SIMILAR_TITLE": "論述相近的最高法院民事裁判（僅供自行查閱）",
    "SIMILAR_NOTE": "以下裁判中，有段落與這句話的意思相近。本工具沒有判斷它們是否適用於您的案件，"
                    "也不保證是最新或唯一的見解。請點連結閱讀原文後自行決定。",
    "CAP_NOTE": "這份書狀的引用太多，有 {n} 筆沒有比對內容。",
    # SPEC_V6 Phase 3: text inside the brief's quotation marks. {src} = 判決 / 條文
    "QUOTE": {
        "EXACT": "書狀引號內的文字，在{src}原文中找得到完全相同的句子。",
        "ELLIPSIS": "書狀引號內的文字（含刪節號），每一段都依序出現在{src}原文中。",
        "CLOSE": "引號內的文字在{src}原文中找不到完全相同的句子，但有一段非常接近（相似度 {pct}%）。"
                 "下方標出不同的字，請核對。",
        "NOT_FOUND": "引號內的文字在{src}原文中找不到完全相同的句子，也沒有很接近的段落。"
                     "下方附上原文中最相近的一段，請核對。",
        "STATUTE_OLD": "本工具只有現行條文；如果引用的是修正前的條文，請自行確認。",
        "TITLE": "書狀引號內的文字",
        "NEAREST": "原文中最相近的一段",
        "DIFF_LEGEND": "刪除線：書狀有、原文沒有；底線：原文有、書狀沒有。",
    },
    "REDACT_NOTE": "送給 AI 服務的句子已先自動遮蔽 {n} 處個人資料（身分證字號、統一編號、電話、電子郵件、地址）；"
                   "人名不會自動遮蔽。",
    "LLM_ERROR_NOTE": "內容比對時有 {n} 次 AI 服務呼叫沒有完成（{why}），相關的引用標為「不確定」或沒有比對內容。字號與條號的查核結果不受影響。",
}

_STATUTE_LEVEL = {
    "LAW_NOT_FOUND": "check", "ARTICLE_NOT_FOUND": "check", "PARAGRAPH_NOT_FOUND": "check",
    "SUBPARAGRAPH_NOT_FOUND": "check", "ARTICLE_DELETED": "notice", "LAW_REPEALED": "notice",
    "LAW_NAME_UNCERTAIN": "unknown", "LAW_OUT_OF_SCOPE": "unknown", "UNRESOLVED_REF": "unknown",
    "FOUND:NOT_IN_FORCE": "notice", "FOUND:MISMATCH": "notice", "FOUND:MATCHES": "ok",
    "FOUND:NOT_STATED": "ok", "FOUND:UNCERTAIN": "ok", "FOUND:NOT_RUN": "ok", "FOUND:PRE_AMENDMENT": "ok",
}
_JUDGMENT_LEVEL = {
    "NOT_FOUND_IN_SCOPE": "check", "NOT_FOUND_CIVIL_ONLY": "notice", "DATA_NOT_COVERED": "unknown",
    "OUT_OF_SCOPE": "unknown", "AMBIGUOUS": "notice",
    "FOUND:COURT_HOLDING": "ok", "FOUND:CONTRADICTED": "check", "FOUND:PARTY_ARGUMENT": "notice",
    "FOUND:LOWER_COURT_VIEW": "notice", "FOUND:NOT_IN_JUDGMENT": "notice", "FOUND:UNCERTAIN": "unknown",
    "FOUND:NOT_RUN": "unknown",
}


def _key(c) -> str:
    status = c.status.value
    if status != "FOUND":
        return status
    if c.type == "STATUTE":
        if c.pre_amendment:
            return "FOUND:PRE_AMENDMENT"
        return "FOUND:NOT_IN_FORCE" if c.not_in_force_note else f"FOUND:{c.l2_label.value}"
    return f"FOUND:{c.l2_label.value}"


def describe(c) -> tuple[str, str, list[str]]:
    """(level, explanation, extra notes) for one citation (SPEC_V2 11.2 / 11.3 / 11.4)."""
    if isinstance(c, OtherAuthority):
        return "unknown", ZH["OTHER"], [ZH["NOTES"]["precedent"]] if c.kind == "決議" else []
    key = _key(c)
    if c.type == "STATUTE":
        level, text, notes = _STATUTE_LEVEL[key], ZH["STATUTE"][key], []
        if c.pre_amendment and c.status.value != "FOUND":
            notes.append(ZH["NOTES"]["pre_amendment"])
            if level == "check":
                level = "notice"          # an old article that no longer exists is normal, not a red flag
    else:
        notes = [ZH["NOTES"][n] for n in ("court_inferred", "procedural_dismissal", "latest_year_note")
                 if getattr(c, n)]
        level, text = _JUDGMENT_LEVEL[key], ZH["JUDGMENT"][key]
        if c.status in (JudgmentStatus.NOT_FOUND_IN_SCOPE, JudgmentStatus.NOT_FOUND_CIVIL_ONLY):
            notes.append(ZH["NOTES"]["not_public"])
        if c.doc_kind in ("判例", "決議"):
            notes.append(ZH["NOTES"]["precedent"])
        if (c.status == JudgmentStatus.FOUND and c.doc_kind in ("判決", "裁定") and c.found_doc_kind
                and c.found_doc_kind != c.doc_kind):
            notes.append(ZH["NOTES"]["kind_differs"].format(written=c.doc_kind, found=c.found_doc_kind))
    note = quote_note(c)
    if note:
        notes.append(note)
        if c.quote_status in (QuoteStatus.NOT_FOUND, QuoteStatus.CLOSE) and level in ("ok", "unknown"):
            level = "notice"          # SPEC_V6 3.2: at least 請留意 (CLOSE too: one changed 不 flips the meaning)
    return level, text, notes


def quote_note(c) -> str | None:
    qs = getattr(c, "quote_status", QuoteStatus.NOT_RUN)
    if qs == QuoteStatus.NOT_RUN:
        return None
    src = "條文" if c.type == "STATUTE" else "判決"
    note = ZH["QUOTE"][qs.value].format(src=src, pct=round((c.quote_similarity or 0) * 100))
    if c.type == "STATUTE" and qs in (QuoteStatus.CLOSE, QuoteStatus.NOT_FOUND):
        note += ZH["QUOTE"]["STATUTE_OLD"]
    return note


def level_of(c) -> str:
    """ok / check / notice / unknown."""
    return describe(c)[0]


PRICE_IN_ENV, PRICE_OUT_ENV = "CITECHECK_PRICE_IN", "CITECHECK_PRICE_OUT"   # US$ per million tokens


def estimate_cost(input_tokens: int, output_tokens: int) -> float | None:
    """SPEC_V6 7.1: the user enters the provider's price; nothing is hard-coded."""
    try:
        p_in, p_out = float(os.environ[PRICE_IN_ENV]), float(os.environ[PRICE_OUT_ENV])
    except (KeyError, ValueError):
        return None
    return round((input_tokens * p_in + output_tokens * p_out) / 1_000_000, 4)


def stats_line(st: RunStats) -> str:
    line = (f"API 呼叫 {st.api_calls} 次、快取命中 {st.cache_hits} 次、新整理裁判 {st.prep_new} 份、"
            f"因上限略過 {st.skipped_by_cap} 筆、耗時 {st.seconds} 秒")
    if st.input_tokens or st.output_tokens:
        line += f"、輸入 {st.input_tokens:,} token、輸出 {st.output_tokens:,} token"
    if st.cost_usd is not None:
        line += f"、估計費用約 US${st.cost_usd:.4f}（依 {PRICE_IN_ENV}／{PRICE_OUT_ENV} 設定的單價）"
    return line


def laws_age_days(laws_update_date: str | None, today: date | None = None) -> int | None:
    m = re.search(r"(\d{4})/(\d{1,2})/(\d{1,2})", laws_update_date or "")
    if not m:
        return None
    return ((today or date.today()) - date(int(m.group(1)), int(m.group(2)), int(m.group(3)))).days


def month_range_note(months: list[str]) -> str:
    if not months:
        return "尚未匯入裁判資料"
    lo, hi = int(months[0][:4]) * 12 + int(months[0][4:]) - 1, int(months[-1][:4]) * 12 + int(months[-1][4:]) - 1
    missing = (hi - lo + 1) - len(set(months))
    return f"{months[0]}–{months[-1]}（缺漏 {missing} 個月）"


EXPORT_TEXT = "下載 Word 註解版"


def render_html(report: Report, today: date | None = None, back_link: bool = False,
                judgment_link_jids: set | None = None, export_link: str | None = None) -> str:
    """back_link: show a link back to the form (only meaningful when served by `citecheck serve`).
    judgment_link_jids: web only; FOUND 判決 jids that get a link to /judgment (SPEC_V4 W3)."""
    from jinja2 import Environment, PackageLoader, select_autoescape

    use_orig = bool(report.original_text)
    text = report.original_text if use_orig else report.normalized_text

    def sp(c):
        return c.original_span if (use_orig and c.original_span) else c.span

    items = sorted([*report.statutes, *report.judgments, *report.other_authorities],
                   key=lambda c: (sp(c).start, sp(c).end))
    rows, pieces, pos = [], [], 0
    counts = {k: 0 for k in LEVEL_LABEL}
    for n, c in enumerate(items, 1):
        level, explanation, notes = describe(c)
        counts[level] += 1
        label = LEVEL_LABEL[level]
        if (getattr(c, "type", "") == "JUDGMENT" and c.status == JudgmentStatus.FOUND
                and c.l2_label == L2Label.NOT_RUN and level == "unknown"):
            label = ID_ONLY_LABEL                              # found, but its content was not compared
        row = {"n": n, "level": level, "color": LEVEL_COLOR[level], "label": label,
               "explanation": explanation, "notes": notes, "kind": getattr(c, "type", "OTHER"),
               "raw": text[sp(c).start:sp(c).end] if use_orig else c.raw}
        if getattr(c, "quoted_text", None):
            row.update(quoted_text=c.quoted_text, quote_status=c.quote_status.value, quote_nearest=c.quote_nearest,
                       quote_diff=(diff_pieces(c.quoted_text, c.quote_nearest)
                                   if c.quote_status == QuoteStatus.CLOSE and c.quote_nearest else None))
        if row["kind"] == "STATUTE":
            row.update(law_name=c.law_name, article=c.article, paragraph=c.paragraph,
                       subparagraph=c.subparagraph, article_text=c.article_text,
                       law_url=c.law_url, article_url=c.article_url)
            if c.is_continuation and c.law_name and c.article:   # "第5項" alone does not say which article
                a, _, b = c.article.partition("-")
                row["context"] = f"（{c.law_name}第{a}條{'之' + b if b else ''}）"
        elif row["kind"] == "JUDGMENT":
            row.update(court=c.court, year=c.year, case_word=c.case_word, case_no=c.case_no,
                       doc_kind=c.found_doc_kind or c.doc_kind, jid=c.jid, pdf_url=c.pdf_url, main_text=c.main_text,
                       claim_sentence=c.claim_sentence, evidence=c.l2_evidence, similar=c.similar,
                       judgment_link=bool(c.status == JudgmentStatus.FOUND and c.jid
                                          and c.jid in (judgment_link_jids or ())))
            if c.l2_evidence:
                row["evidence_role"] = ZH["ROLE"][c.l2_evidence.segment_role.value]
                row["evidence_relation"] = ZH["RELATION"][c.l2_evidence.relation.value]
        rows.append(row)
        start, end = max(sp(c).start, pos), sp(c).end    # an overlapping span starts where the previous ended
        if end > start:
            pieces.append({"text": text[pos:start], "color": None, "n": n})
            pieces.append({"text": text[start:end], "color": LEVEL_COLOR[level], "label": label, "n": n})
            pos = end
    pieces.append({"text": text[pos:], "color": None, "n": 0})

    cov = report.data_coverage
    age = laws_age_days(cov.laws_update_date, today)
    env = Environment(loader=PackageLoader("citecheck", "templates"), autoescape=select_autoescape(["html", "j2"]))
    return env.get_template("report.html.j2").render(
        r=report, cov=cov, rows=rows, pieces=pieces, counts=counts, labels=LEVEL_LABEL, colors=LEVEL_COLOR,
        header=HEADER_STATEMENT, disclaimer=DISCLAIMER, sources=SOURCES_LINE, zh=ZH,
        cap_note=ZH["CAP_NOTE"].format(n=report.stats.skipped_by_cap) if report.stats.skipped_by_cap > 0 else None,
        llm_error_note=(ZH["LLM_ERROR_NOTE"].format(n=report.stats.llm_errors, why=report.stats.llm_error_message or "原因不明")
                        if report.stats.llm_errors > 0 else None),
        redact_note=(ZH["REDACT_NOTE"].format(n=report.stats.redacted)
                     if report.llm_model or report.stats.redacted else None),
        months_note=month_range_note(cov.months_imported),
        years_note="、".join(str(y) for y in cov.covered_years) or "無",
        judgment_link_text=JUDGMENT_LINK_TEXT,
        stale=STALE_LAWS_LINE if age is not None and age > 90 else None,
        stats_line=stats_line(report.stats), law_link=LAW_LINK_TEXT, article_link=ARTICLE_LINK_TEXT,
        pdf_link=PDF_LINK_TEXT, versions="、".join(f"{k} {v}" for k, v in report.versions.items()),
        model=report.llm_model or "未使用", help=LEVEL_HELP, overview_title=OVERVIEW_TITLE,
        overview=sorted(rows, key=lambda r: (LEVEL_ORDER.index(r["level"]), r["n"])),
        back_link=BACK_LINK_TEXT if back_link else None, export_link=export_link, export_text=EXPORT_TEXT)


def write_html(report: Report, out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / "report.html"
    p.write_text(render_html(report), encoding="utf-8")
    return p
