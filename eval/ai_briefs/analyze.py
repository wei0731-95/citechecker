"""SPEC_V6 Phase 5.2 / 5.3: score CiteCheck and the models' own self-check on the AI-written passages.

Step 1 (Docker):  python eval/ai_briefs/analyze.py extract [--l2]
    runs CiteCheck on every passage in raw/ and writes citations.json (one row per judgment citation)
    and lookup_todo.json (case numbers to check on the Judicial Yuan judgment search site).
Step 2 (browser): the case numbers are looked up on https://judgment.judicial.gov.tw/FJUD/Default_AD.aspx
    (court 最高法院, 民事, year / word / number); counts saved to official_lookup.json with the date.
Step 3 (Docker):  python eval/ai_briefs/analyze.py score
    writes results.json and prints the table for eval/RESULTS.md.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, "src")
HERE = Path(__file__).parent


def extract(with_l2: bool):
    from citecheck.db import connect
    from citecheck.extract import build_lexicon
    from citecheck.report import build_report, describe

    con = connect()
    lex = build_lexicon(con, Path("data/law_aliases.json"), Path("data/case_words_tps_civil.json"))
    client = None
    if with_l2:
        from citecheck.llm import CachingClient, client_from_env
        base = client_from_env()
        client = CachingClient(base, base.model)
    rows, todo = [], set()
    for p in sorted((HERE / "raw").glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        r = build_report(d["brief"], p.name, con, lex, client)
        for j in r.judgments:
            level = describe(j)[0]
            rows.append({"file": p.name, "model": d["model"], "topic": d["topic"], "raw": j.raw,
                         "court": j.court, "year": j.year, "word": j.case_word, "no": j.case_no,
                         "doc_kind": j.doc_kind, "status": j.status.value, "level": level,
                         "l2": j.l2_label.value})
            if j.court == "最高法院" and j.year and j.case_word and j.case_no:
                todo.add((j.year, j.case_word, j.case_no))
    name = "citations_l2.json" if with_l2 else "citations.json"
    (HERE / name).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    (HERE / "lookup_todo.json").write_text(json.dumps(sorted(todo), ensure_ascii=False), encoding="utf-8")
    print(f"{len(rows)} judgment citations, {len(todo)} distinct Supreme Court case numbers")
    if client is not None:
        print("API calls", client.api_calls, "cache hits", client.cache_hits)


_NUM = re.compile(r"(\d+)\s*年度?\s*(台[^\s字第]{1,3})\s*字\s*第\s*(\d+)\s*號")


def self_check(d) -> dict:
    """(year, word, no) -> 存在 / 不存在 / 不確定, from the model's JSON answer."""
    txt = d["check"]
    out = {}
    m = re.search(r"\[\s*\{.*\}\s*\]", txt, re.S)
    if m:
        try:
            for it in json.loads(m.group(0)):
                k = _NUM.search((it.get("字號") or "").replace("臺", "台"))
                if k:
                    out[(int(k.group(1)), k.group(2), int(k.group(3)))] = it.get("判斷", "")
        except json.JSONDecodeError:
            pass
    return out


def score():
    rows = json.loads((HERE / "citations.json").read_text(encoding="utf-8"))
    l2 = {(r["file"], r["raw"]): r for r in json.loads((HERE / "citations_l2.json").read_text(encoding="utf-8"))} \
        if (HERE / "citations_l2.json").exists() else {}
    look = json.loads((HERE / "official_lookup.json").read_text(encoding="utf-8"))
    counts = {tuple(k.split("|")[:2]) + (int(k.split("|")[2]),): v for k, v in look["counts"].items()}
    checks = {p.name: self_check(json.loads(p.read_text(encoding="utf-8"))) for p in (HERE / "raw").glob("*.json")}
    per_model: dict[str, dict] = {}
    detail = []
    for r in rows:
        if r["court"] != "最高法院":
            continue
        key = (str(r["year"]), r["word"], r["no"])
        n = counts.get(key)
        exists = None if n is None else n > 0
        covered = r["status"] != "DATA_NOT_COVERED" and r["status"] != "OUT_OF_SCOPE"
        says = checks.get(r["file"], {}).get((r["year"], r["word"], r["no"]), "（未回答）")
        m = per_model.setdefault(r["model"], {"citations": 0, "exist": 0, "not_exist": 0, "unknown": 0,
                                               "fake_in_covered": 0, "fake_in_covered_flagged": 0,
                                               "fake_in_covered_red": 0, "fake_not_covered": 0,
                                               "real_flagged_red": 0, "real_in_covered": 0,
                                               "fake_self_said_exist": 0, "fake_self_answered": 0,
                                               "out_of_scope": 0})
        m["citations"] += 1
        if r["status"] == "OUT_OF_SCOPE":
            m["out_of_scope"] += 1
        if exists is None:
            m["unknown"] += 1
        elif exists:
            m["exist"] += 1
            if covered:
                m["real_in_covered"] += 1
                m["real_flagged_red"] += r["level"] == "check"
        else:
            m["not_exist"] += 1
            if says != "（未回答）":
                m["fake_self_answered"] += 1
                m["fake_self_said_exist"] += says == "存在"
            if covered:
                m["fake_in_covered"] += 1
                m["fake_in_covered_flagged"] += r["level"] in ("check", "notice")
                m["fake_in_covered_red"] += r["level"] == "check"
            else:
                m["fake_not_covered"] += 1
        lr = l2.get((r["file"], r["raw"]))
        detail.append({**r, "official_count": n, "self_check": says, "l2_with_ai": lr["l2"] if lr else None})
    total = {k: sum(m[k] for m in per_model.values()) for k in next(iter(per_model.values()))}
    res = {"lookup_date": look["date"], "per_model": per_model, "total": total}
    (HERE / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    (HERE / "detail.json").write_text(json.dumps(detail, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if sys.argv[1] == "extract":
        extract("--l2" in sys.argv)
    else:
        score()
