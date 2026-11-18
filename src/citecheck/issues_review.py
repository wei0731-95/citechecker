"""AI review of the issue tables (REVIEW_V5 problem 2): faithfulness per cell and coverage per judgment.

SPEC_V4 §4 asked for this with sub-agents; here it calls the API directly through llm.py, one short call per cell
and one per judgment. The reviewer must be a different model from the one that wrote the table, so a model never
checks itself. Every number is AI-labelled and not reviewed by a person.
"""
import json
import random
import re
import sqlite3
from pathlib import Path

from .index import segments_of
from .issues import CELLS, ISSUES_PROMPT_VERSION, load_issues, sentences
from .llm import log_failure
from .sides import SPEAKER_LABEL, numbered_reason

FAITHFUL_THRESHOLD = 0.90          # SPEC_V4 §8 item 3
COVERAGE_THRESHOLD = 0.80
AI_LABEL = "（AI 標註，未經人工複核）"
CELL_NAME = {"appellant": "上訴人主張", "appellee": "被上訴人主張", "lower_court": "原審見解", "supreme_court": "最高法院見解"}

FAITHFUL_SYSTEM = ("你是嚴謹的法律文件審查員。你會看到一句摘要，以及它所依據的判決原文。"
                   "只依原文判斷，不要用自己的法律知識。"
                   '只輸出 JSON：{"faithful":true,"reason":"一句理由"}，faithful 是 true 或 false。')
FAITHFUL_QUESTION = "這句摘要是否忠實反映這些原文的內容？"
COVERAGE_SYSTEM = ("你是嚴謹的法律文件審查員。你會看到一件最高法院民事判決的主文、理由段落，以及別人整理出的爭點名稱。"
                   "只依原文判斷，不要用自己的法律知識。"
                   '只輸出 JSON：{"covered":true,"missing":["沒有列出的爭點"],"reason":"一句理由"}。')
COVERAGE_QUESTION = "這些爭點是否涵蓋了最高法院論述的主要問題？"


def _json(raw: str) -> dict | None:
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    a, b = s.find("{"), s.rfind("}")
    try:
        d = json.loads(s[a:b + 1]) if a >= 0 and b > a else None
    except json.JSONDecodeError:
        return None
    return d if isinstance(d, dict) else None


def _ask(client, system: str, user: str, key: str) -> dict | None:
    for _ in range(2):
        raw = client.complete(system, user, max_tokens=400)
        d = _json(raw)
        if d is not None and isinstance(d.get(key), bool):
            return d
        log_failure(f"issues-review: no boolean {key}", raw)
        forget = getattr(client, "forget", None)
        if forget:
            forget(system, user)
    return None


def cell_source(cell: dict, by_idx: dict) -> str:
    """What the cell rests on: its quoted sentences (prompt v2), else its whole paragraphs."""
    if cell.get("quotes"):
        out = []
        for i, t in cell["quotes"]:
            sents = sentences(by_idx[i].text) if i in by_idx else []
            if 1 <= t <= len(sents):
                out.append(sents[t - 1])
        if out:
            return "\n".join(out)
    return "\n".join(by_idx[i].text for i in cell["paras"] if i in by_idx)


def review_one(con: sqlite3.Connection, jid: str, client) -> dict | None:
    """{jid, cells: [...], coverage: {...}} for one stored ok table, or None when there is none."""
    stored = load_issues(con, jid)
    if not stored or stored["status"] != "ok":
        return None
    segs = segments_of(con, jid)
    by_idx = {s.index: s for s in segs}
    res = stored["result"]
    cells = []
    for n, it in enumerate(res["issues"], 1):
        for k in CELLS:
            c = it[k]
            if not c:
                continue
            user = f"摘要：{c['summary']}\n\n原文：\n{cell_source(c, by_idx)}\n\n{FAITHFUL_QUESTION}"
            d = _ask(client, FAITHFUL_SYSTEM, user, "faithful")
            cells.append({"issue": n, "title": it["title"], "cell": k, "summary": c["summary"],
                          "faithful": d["faithful"] if d else None, "reason": (d or {}).get("reason", "")})
    main = "\n".join(s.text for s in segs if s.part == "main")
    body = "\n".join(f"[{n}][{SPEAKER_LABEL[sp]}] {s.text}" for n, sp, s in numbered_reason(segs))
    titles = "\n".join(f"{n}. {it['title']}" for n, it in enumerate(res["issues"], 1))
    d = _ask(client, COVERAGE_SYSTEM, f"主文：{main}\n\n理由段落：\n{body}\n\n整理出的爭點：\n{titles}\n\n{COVERAGE_QUESTION}",
             "covered")
    coverage = {"covered": d["covered"] if d else None, "missing": [str(x) for x in (d or {}).get("missing") or []],
                "reason": (d or {}).get("reason", "")}
    return {"jid": jid, "table_model": stored["model"], "prompt_version": stored["prompt_version"],
            "cells": cells, "coverage": coverage}


def review_samples(con: sqlite3.Connection, client, out_dir, n: int = 20, seed: int = 42) -> str:
    """Review the same random sample as issues-samples. Writes _review.jsonl and _review.md; returns the summary."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    jids = [r[0] for r in con.execute("SELECT jid FROM judgments WHERE doc_kind='判決' ORDER BY jid")]
    jids = random.Random(seed).sample(jids, min(n, len(jids)))
    rows, skipped = [], []
    for jid in jids:
        r = review_one(con, jid, client)
        (rows.append(r) if r else skipped.append(jid))
    with open(out_dir / "_review.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    cells = [c for r in rows for c in r["cells"]]
    judged = [c for c in cells if c["faithful"] is not None]
    yes = sum(c["faithful"] for c in judged)
    cov = [r for r in rows if r["coverage"]["covered"] is not None]
    cov_yes = sum(r["coverage"]["covered"] for r in cov)
    rate = yes / len(judged) if judged else None
    cov_rate = cov_yes / len(cov) if cov else None
    old = sum(r["prompt_version"] != ISSUES_PROMPT_VERSION for r in rows)
    same = sum(r["table_model"] == getattr(client, "model", None) for r in rows)
    lines = [f"# 爭點表複核{AI_LABEL}", "",
             f"- 抽樣 {len(jids)} 份（seed {seed}），有爭點表可複核 {len(rows)} 份，沒有爭點表而跳過 {len(skipped)} 份"
             + (f"（其中 {old} 份是舊版提示詞的結果）" if old else ""),
             *([f"- 注意：{same} 份的爭點表與複核是同一個模型，等於自己檢查自己，這些份的數字不可靠"] if same else []),
             f"- 複核模型：{getattr(client, 'model', '—')}；API 呼叫 {getattr(client, 'api_calls', '—')} 次，"
             f"快取命中 {getattr(client, 'cache_hits', '—')} 次",
             f"- 忠實率：{yes}/{len(judged)}" + (f" = {rate:.3f}" if rate is not None else "")
             + f"（門檻 {FAITHFUL_THRESHOLD}）；無法判斷 {len(cells) - len(judged)} 格{AI_LABEL}",
             f"- 涵蓋率：{cov_yes}/{len(cov)}" + (f" = {cov_rate:.3f}" if cov_rate is not None else "")
             + f"（門檻 {COVERAGE_THRESHOLD}）；無法判斷 {len(rows) - len(cov)} 份{AI_LABEL}"]
    passed = rate is not None and cov_rate is not None and rate >= FAITHFUL_THRESHOLD and cov_rate >= COVERAGE_THRESHOLD
    lines.append(f"- 結論：{'通過門檻' if passed else '未通過門檻或資料不足，請看下列每一個「否」'}")
    no_cells = [(r["jid"], c) for r in rows for c in r["cells"] if c["faithful"] is False]
    if no_cells:
        lines += ["", "## 判為不忠實的格子"]
        lines += [f"- {jid} 爭點 {c['issue']}「{c['title']}」{CELL_NAME[c['cell']]}：{c['summary']}　→ {c['reason']}"
                  for jid, c in no_cells]
    no_cov = [r for r in rows if r["coverage"]["covered"] is False]
    if no_cov:
        lines += ["", "## 判為涵蓋不足的判決"]
        lines += [f"- {r['jid']}：{r['coverage']['reason']}　漏列：{'、'.join(r['coverage']['missing']) or '—'}"
                  for r in no_cov]
    text = "\n".join(lines)
    (out_dir / "_review.md").write_text(text + "\n", encoding="utf-8")
    return text
