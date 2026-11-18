"""AI-organised 爭點 table of one 最高法院 civil 判決 (SPEC_V4 Phase I; prompt v2 2026-11-18).

The model only sees the 主文 and the numbered, speaker-labelled 理由 paragraphs, with every sentence numbered.
Every cell it fills must cite sentences ("段.句") of paragraphs spoken by that side (validated here); a result that
fails validation is never shown. Prompt v2: sentence-level citations, and favors = whose argument the court
adopted on this issue (not who finally won) -- judgment_lab findings and REVIEW_V5 problem 3.
Database work stays on the calling thread; only call_issues() touches the LLM.
"""
import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

from pydantic import BaseModel, ValidationError

from .index import segments_of
from .llm import log_failure as _log_failure
from .prep import current_model
from .segment import SEGMENT_RULES_VERSION
from .sides import SPEAKER_LABEL, Speaker, numbered_reason, plaintiff_by_rule

ISSUES_PROMPT_VERSION = 2
ISSUES_MAX_TOKENS = 3000
ISSUES_MAX_CHARS = 20_000
MAX_ISSUES = 6
MAX_TITLE = 30
MAX_SUMMARY = 60
MAX_QUOTES = 3

ISSUES_SYSTEM_PROMPT = """你是法律文件整理助手。你會收到最高法院一件民事判決的主文，以及理由欄中已編號、已標示說話者的段落。
說話者標示的意思：上訴人、被上訴人；當事人（無法判別是哪一方）；原審（原審或第一審法院）；本院（最高法院）。
你的工作：找出這件判決的爭點，整理各方在每個爭點上的立場。
規則：
1. 爭點是當事人實際爭執、而且原審或本院有論述的問題。最多 6 個，依本院論述的順序排列。爭點名稱不超過 30 字。
2. 每一方的立場用一句話摘要，不超過 60 字，並列出依據的原文句子。段落中的 {1}、{2}… 是句子編號，引用寫成「段落編號.句子編號」，例如第 3 段的第 2 句寫成 "3.2"。每格引用 1 到 3 句最直接的句子。只能引用該方的段落：appellant 只能引用「上訴人」或「當事人」段落；appellee 只能引用「被上訴人」或「當事人」段落；lower_court 只能引用「原審」段落；supreme_court 只能引用「本院」段落。
3. 某一方在這個爭點沒有表示意見時，該欄輸出 null。不要推測。
4. 本院段落中轉述原審或當事人說法的句子，不是本院的見解。supreme_court 只摘要本院自己的判斷。
5. supreme_vs_lower：本院對原審在這個爭點的見解，AGREE 是維持，DISAGREE 是指摘或不採，NOT_ADDRESSED 是未論及。
6. favors：本院在這個爭點上採取哪一方的說法：APPELLANT（上訴人）、APPELLEE（被上訴人），或 NONE（本院沒有採取任何一方的說法，或無法判斷）。這不是指最後誰勝訴。
7. plaintiff：第一審起訴的一方是 APPELLANT、APPELLEE，或 UNKNOWN。
8. 只依提供的文字判斷，不得用你自己的法律知識補充。只輸出 JSON，不要任何其他文字。"""

ISSUES_USER_SUFFIX = """

請輸出：
{"plaintiff":"APPELLEE","issues":[{"title":"…","appellant":{"summary":"…","quotes":["1.2"]},"appellee":null,"lower_court":{"summary":"…","quotes":["3.1","4.2"]},"supreme_court":{"summary":"…","quotes":["6.3"]},"supreme_vs_lower":"DISAGREE","favors":"APPELLANT"}]}"""

NOTE_LOWER_EMPTY = "原審欄空白，「本院與原審的關係」僅供參考。"
NOTE_NO_REVERSAL = "主文沒有廢棄原判決，這一列的判斷請對照原文。"

CELLS = ("appellant", "appellee", "lower_court", "supreme_court")
# who may be cited in each cell (I2 rule 2)
ALLOWED = {
    "appellant": {Speaker.APPELLANT, Speaker.PARTY_UNKNOWN},
    "appellee": {Speaker.APPELLEE, Speaker.PARTY_UNKNOWN},
    "lower_court": {Speaker.LOWER_COURT},
    "supreme_court": {Speaker.SUPREME_COURT},
}
VS = ("AGREE", "DISAGREE", "NOT_ADDRESSED")
# what the favors column means, by prompt version (v1 was read two ways: REVIEW_V5 problem 3)
FAVORS_LABEL = {1: "有利", 2: "本院採哪一方說法"}
FAVORS = ("APPELLANT", "APPELLEE", "NONE")
PLAINTIFF = ("APPELLANT", "APPELLEE", "UNKNOWN")


# ------------------------------------------------------------------ input
_SENTENCE_END = re.compile(r"(?<=[。；])")


def sentences(text: str) -> list[str]:
    """A paragraph cut after every 。 or ；. A piece of fewer than 6 characters joins the one before it.
    The numbering the model cites ("段.句") depends on this function: change it only with ISSUES_PROMPT_VERSION."""
    out: list[str] = []
    for piece in _SENTENCE_END.split(text):
        if not piece.strip():
            continue
        if out and _len(piece) < 6:
            out[-1] += piece
        else:
            out.append(piece)
    return [p.strip() for p in out] or [text.strip()]


@dataclass
class IssuesInput:
    main: str
    rows: list                      # [(number, Speaker, Segment)]
    user: str
    too_long: bool
    speakers: dict[int, Speaker] = field(default_factory=dict)
    idx: dict[int, int] = field(default_factory=dict)       # number -> segments.idx
    sentence_count: dict[int, int] = field(default_factory=dict)


def build_input(segments) -> IssuesInput:
    main = "\n".join(s.text for s in segments if s.part == "main")
    rows = numbered_reason(segments)
    split = {n: sentences(s.text) for n, _, s in rows}
    lines = [f"[{n}][{SPEAKER_LABEL[sp]}] " + "".join(f"{{{k}}}{t}" for k, t in enumerate(split[n], 1))
             for n, sp, s in rows]
    user = "主文：" + main + "\n\n理由段落：\n" + "\n".join(lines) + ISSUES_USER_SUFFIX
    size = len(main) + sum(len(ln) for ln in lines)
    return IssuesInput(main, rows, user, size > ISSUES_MAX_CHARS,
                       {n: sp for n, sp, _ in rows}, {n: s.index for n, _, s in rows},
                       {n: len(v) for n, v in split.items()})


# ------------------------------------------------------------------ validation
class _Cell(BaseModel):
    summary: str
    quotes: list[str] = []          # "段.句" (prompt v2)
    paras: list[int] = []           # paragraph numbers (v1; still accepted when a cell has no quotes)


class _Issue(BaseModel):
    title: str
    appellant: _Cell | None
    appellee: _Cell | None
    lower_court: _Cell | None
    supreme_court: _Cell | None
    supreme_vs_lower: str
    favors: str


class _Response(BaseModel):
    plaintiff: str
    issues: list[_Issue]


def _len(s: str) -> int:
    return len(re.sub(r"\s", "", s))


_QUOTE = re.compile(r"^\s*(\d+)\s*[.．]\s*(\d+)\s*$")


def _quotes(c: _Cell) -> list[tuple[int, int]] | None:
    """(paragraph, sentence) pairs, first MAX_QUOTES distinct; None when one is not written as 段.句."""
    out: list[tuple[int, int]] = []
    for q in c.quotes:
        m = _QUOTE.match(str(q))
        if not m:
            return None
        pair = (int(m.group(1)), int(m.group(2)))
        if pair not in out:
            out.append(pair)
    return out[:MAX_QUOTES]


def _cited_paras(c: _Cell) -> list[int]:
    q = _quotes(c) or []
    return list(dict.fromkeys([p for p, _ in q] if q else c.paras))


def _issue_problem(n: int, it: _Issue, inp: IssuesInput) -> str | None:
    """None when issue n passes every per-issue rule; otherwise the reason (for the failure log)."""
    if not 1 <= _len(it.title) <= MAX_TITLE:
        return f"issue {n}: bad title length"
    if it.supreme_vs_lower not in VS or it.favors not in FAVORS:
        return f"issue {n}: bad enum"
    filled = 0
    for k in CELLS:
        c = getattr(it, k)
        if c is None:
            continue
        filled += 1
        if not 1 <= _len(c.summary) <= MAX_SUMMARY:
            return f"issue {n}.{k}: bad summary length"
        q = _quotes(c)
        if q is None:
            return f"issue {n}.{k}: a quote is not written as 段.句"
        if not q and not c.paras:
            return f"issue {n}.{k}: no paragraph cited"
        for p in _cited_paras(c):
            if p not in inp.speakers:
                return f"issue {n}.{k}: paragraph {p} does not exist"
            if inp.speakers[p] not in ALLOWED[k]:
                return f"issue {n}.{k}: paragraph {p} is spoken by {inp.speakers[p].value}"
        for p, t in q:
            if not 1 <= t <= inp.sentence_count.get(p, 0):
                return f"issue {n}.{k}: sentence {p}.{t} does not exist"
    if filled < 2:
        return f"issue {n}: fewer than two cells filled"
    if it.supreme_court is None and it.supreme_vs_lower != "NOT_ADDRESSED":
        return f"issue {n}: no 本院 cell but supreme_vs_lower={it.supreme_vs_lower}"
    if it.supreme_court is None and it.favors != "NONE":                      # SPEC_V5 J2
        return f"issue {n}: no 本院 cell but favors={it.favors}"
    return None


def parse_issues(raw: str, inp: IssuesInput) -> dict:
    """Validated result {plaintiff, issues, dropped}; paragraph numbers are still numbers.

    The whole response is rejected (ValueError) for broken JSON, a bad plaintiff, 0 or more than 6 issues,
    or when no issue is valid. Otherwise only the issues that break a per-issue rule are dropped (SPEC_V5 J1);
    their reasons are in `dropped`."""
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b < a:
        raise ValueError("no JSON object")
    try:
        resp = _Response.model_validate(json.loads(s[a:b + 1]))
    except (json.JSONDecodeError, ValidationError) as e:
        raise ValueError(str(e)) from e
    if resp.plaintiff not in PLAINTIFF:
        raise ValueError(f"bad plaintiff {resp.plaintiff}")
    if not 1 <= len(resp.issues) <= MAX_ISSUES:
        raise ValueError(f"issue count {len(resp.issues)}")
    has_reversal = "廢棄" in inp.main
    out, dropped = [], []
    for n, it in enumerate(resp.issues, 1):
        problem = _issue_problem(n, it, inp)
        if problem:
            dropped.append({"n": n, "reason": problem})
            continue
        cells = {k: ({"summary": getattr(it, k).summary.strip(), "paras": _cited_paras(getattr(it, k)),
                      "quotes": [list(x) for x in _quotes(getattr(it, k))]}
                     if getattr(it, k) else None) for k in CELLS}
        notes = []
        if cells["lower_court"] is None and it.supreme_vs_lower != "NOT_ADDRESSED":
            notes.append(NOTE_LOWER_EMPTY)
        if not has_reversal and it.supreme_vs_lower == "DISAGREE":
            notes.append(NOTE_NO_REVERSAL)
        out.append({"title": it.title.strip(), **cells, "supreme_vs_lower": it.supreme_vs_lower,
                    "favors": it.favors, "notes": notes})
    if not out:
        raise ValueError("no valid issue: " + "; ".join(d["reason"] for d in dropped))
    return {"plaintiff": resp.plaintiff, "issues": out, "dropped": dropped}


def call_issues(client, inp: IssuesInput) -> dict | None:
    """LLM calls only (safe in a worker thread). Validated result, or None after two failed attempts."""
    for _ in range(2):
        raw = client.complete(ISSUES_SYSTEM_PROMPT, inp.user, max_tokens=ISSUES_MAX_TOKENS)
        try:
            res = parse_issues(raw, inp)
            for d in res["dropped"]:                                  # SPEC_V5 J1
                _log_failure(d["reason"], raw)
            return res
        except ValueError as e:
            _log_failure(str(e), raw)
            forget = getattr(client, "forget", None)
            if forget:
                forget(ISSUES_SYSTEM_PROMPT, inp.user)
    return None


# ------------------------------------------------------------------ plaintiff label (I4)
def plaintiff_agreed(ai: str | None, rule: Speaker | None) -> str | None:
    """APPELLANT | APPELLEE when the AI and the rule agree on a known side; otherwise None."""
    if rule is not None and ai in ("APPELLANT", "APPELLEE") and ai == rule.value:
        return ai
    return None


# ------------------------------------------------------------------ storage (I5)
def _stored(con: sqlite3.Connection, jid: str):
    return con.execute("SELECT status, model, prompt_version, segment_rules_version, result_json "
                       "FROM judgment_issues WHERE jid=?", (jid,)).fetchone()


def _reusable(row, model: str | None) -> bool:
    return (row is not None and row[0] in ("ok", "too_long") and row[1] == model
            and row[2] == ISSUES_PROMPT_VERSION and row[3] == SEGMENT_RULES_VERSION)


def _write(con: sqlite3.Connection, jid: str, status: str, model: str | None, result: dict | None) -> None:
    con.execute("INSERT OR REPLACE INTO judgment_issues(jid, status, model, prompt_version, "
                "segment_rules_version, created_at, result_json) VALUES(?,?,?,?,?,?,?)",
                (jid, status, model, ISSUES_PROMPT_VERSION, SEGMENT_RULES_VERSION,
                 datetime.now().astimezone().isoformat(),
                 json.dumps(result, ensure_ascii=False) if result is not None else None))
    con.commit()


def load_issues(con: sqlite3.Connection, jid: str) -> dict | None:
    """Stored row as {status, model, prompt_version, result} (result None unless status is ok), or None."""
    row = _stored(con, jid)
    if row is None:
        return None
    return {"status": row[0], "model": row[1], "prompt_version": row[2],
            "result": json.loads(row[4]) if row[4] else None}


def ensure_issues(con: sqlite3.Connection, jid: str, client) -> str | None:
    """'ok' | 'failed' | 'too_long', calling the model only when there is no reusable stored result.
    None when the judgment is not an indexed 判決."""
    kind = con.execute("SELECT doc_kind FROM judgments WHERE jid=?", (jid,)).fetchone()
    if kind is None or kind[0] != "判決":
        return None
    segs = segments_of(con, jid)
    if not segs:
        return None
    model = current_model(client)
    row = _stored(con, jid)
    if _reusable(row, model):
        return row[0]
    inp = build_input(segs)
    if inp.too_long:
        _write(con, jid, "too_long", model, None)
        return "too_long"
    res = call_issues(client, inp)
    if res is None:
        _write(con, jid, "failed", model, None)
        return "failed"
    rule = plaintiff_by_rule(segs)
    stored = {
        "plaintiff_ai": res["plaintiff"],
        "plaintiff_rule": rule.value if rule else None,
        "plaintiff": plaintiff_agreed(res["plaintiff"], rule),
        "dropped_count": len(res["dropped"]),
        # paragraph numbers -> segments.idx; quotes stored as [segments.idx, sentence number from 1]
        "issues": [{**it, **{k: ({"summary": it[k]["summary"], "paras": [inp.idx[p] for p in it[k]["paras"]],
                                  "quotes": [[inp.idx[p], t] for p, t in it[k]["quotes"]]}
                                 if it[k] else None) for k in CELLS}} for it in res["issues"]],
    }
    _write(con, jid, "ok", model, stored)
    return "ok"


# ------------------------------------------------------------------ plain-text table (I6)
def format_text(jid: str, stored: dict, segs) -> str:
    by_idx = {s.index: s for s in segs}
    lab = {"APPELLANT": "上訴人", "APPELLEE": "被上訴人"}
    pl = stored.get("plaintiff")
    version = 1 if any(it[k] and "quotes" not in it[k] for it in stored["issues"] for k in CELLS) else 2
    out = [f"{jid}"]
    for n, it in enumerate(stored["issues"], 1):
        out.append(f"\n爭點 {n}：{it['title']}")
        for k, name in (("appellant", "上訴人" + ("（第一審原告）" if pl == "APPELLANT" else
                                                 "（第一審被告）" if pl == "APPELLEE" else "")),
                        ("appellee", "被上訴人" + ("（第一審原告）" if pl == "APPELLEE" else
                                                   "（第一審被告）" if pl == "APPELLANT" else "")),
                        ("lower_court", "原審見解"), ("supreme_court", "最高法院見解")):
            c = it[k]
            out.append(f"  {name}：" + (f"{c['summary']}（原文：{'、'.join(str(by_idx[i].index) for i in c['paras'])}）"
                                      if c else "（未表示意見）"))
            for i, t in (c or {}).get("quotes", []):
                sents = sentences(by_idx[i].text) if i in by_idx else []
                if 1 <= t <= len(sents):
                    out.append(f"    「{sents[t - 1]}」")
        vs = {"AGREE": "維持原審", "DISAGREE": "不採原審", "NOT_ADDRESSED": "未論及"}[it["supreme_vs_lower"]]
        fv = {"APPELLANT": "上訴人", "APPELLEE": "被上訴人", "NONE": "—"}[it["favors"]]
        out.append(f"  結果：本院：{vs}　{FAVORS_LABEL[version]}：{fv}")
        for note in it.get("notes", []):
            out.append(f"  註記：{note}")
    return "\n".join(out)


# ------------------------------------------------------------------ samples (I6)
def write_samples(con: sqlite3.Connection, client, out_dir, n: int = 20, seed: int = 42) -> str:
    """Generate issue tables for n random 判決, one .md each plus _summary.md. Returns the summary text."""
    import random
    import time
    from pathlib import Path

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    jids = [r[0] for r in con.execute("SELECT jid FROM judgments WHERE doc_kind='判決' ORDER BY jid")]
    jids = random.Random(seed).sample(jids, min(n, len(jids)))
    t0 = time.time()
    status_count: dict = {}
    n_issues: dict[int, int] = {}
    blank = {k: 0 for k in CELLS}
    total_issues = 0
    notes = {NOTE_LOWER_EMPTY: 0, NOTE_NO_REVERSAL: 0}
    plaintiff_diff = plaintiff_agree = plaintiff_undecided = 0
    dropped_total = dropped_docs = 0
    for jid in jids:
        status = ensure_issues(con, jid, client) or "no_segments"
        status_count[status] = status_count.get(status, 0) + 1
        lines = [f"# {jid}（{status}）", ""]
        if status == "ok":
            stored = load_issues(con, jid)["result"]
            lines.append(format_text(jid, stored, segments_of(con, jid)))
            dc = stored.get("dropped_count", 0)
            dropped_total += dc
            dropped_docs += dc > 0
            its = stored["issues"]
            n_issues[len(its)] = n_issues.get(len(its), 0) + 1
            for it in its:
                total_issues += 1
                for k in CELLS:
                    blank[k] += it[k] is None
                for note in it["notes"]:
                    notes[note] += 1
            if stored["plaintiff"]:
                plaintiff_agree += 1
            elif stored["plaintiff_rule"] and stored["plaintiff_ai"] in ("APPELLANT", "APPELLEE") \
                    and stored["plaintiff_rule"] != stored["plaintiff_ai"]:
                plaintiff_diff += 1
            else:
                plaintiff_undecided += 1
        (out_dir / (jid.replace(",", "_") + ".md")).write_text("\n".join(lines) + "\n", encoding="utf-8")
    calls = getattr(client, "api_calls", None)
    s = ["# 爭點整理抽樣摘要", "", f"- 抽樣 {len(jids)} 份（seed {seed}）",
         f"- 狀態：" + "、".join(f"{k} {v}" for k, v in sorted(status_count.items())),
         f"- API 呼叫次數：{calls}，快取命中：{getattr(client, 'cache_hits', None)}，耗時 {time.time() - t0:.0f} 秒",
         "- 爭點數分布：" + "、".join(f"{k} 個 {v} 份" for k, v in sorted(n_issues.items())),
         "- 各欄空白比例：" + "、".join(f"{k} {blank[k] / total_issues:.0%}" for k in CELLS) if total_issues else "- 無成功結果",
         f"- 被丟掉的爭點：{dropped_total} 個（{dropped_docs} 份）",
         f"- 註記次數：原審欄空白 {notes[NOTE_LOWER_EMPTY]}、主文未廢棄卻有 DISAGREE {notes[NOTE_NO_REVERSAL]}",
         f"- 第一審原告：AI 與規則一致 {plaintiff_agree}、不一致 {plaintiff_diff}、其餘（任一方無法判斷）{plaintiff_undecided}"]
    text = "\n".join(s)
    (out_dir / "_summary.md").write_text(text + "\n", encoding="utf-8")
    return text
