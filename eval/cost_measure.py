"""SPEC_V6 Phase 7.1.3: time, API calls and tokens per brief, on a first run and on a cached run.

Run in Docker from the project root, with the AI settings in the environment:
    python eval/cost_measure.py --db data/cost_eval.db --out eval/results_cost

The database given with --db is changed (its judgment preparations are deleted first so that the first
run is a real first run): pass a copy, never data/citecheck.db. The AI cache is a new empty folder
inside --out, so earlier answers in data/llm_cache are not used; it is deleted at the end.

Briefs: the numbered samples/*.txt and the 30 AI-written passages in eval/ai_briefs/raw/. They run one after
another, as a firm would: a judgment prepared for one brief is not prepared again for a later one.
Estimated cost appears only when CITECHECK_PRICE_IN / CITECHECK_PRICE_OUT are set (no price is
written into the code).
"""
import argparse
import json
import shutil
import sqlite3
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from citecheck.db import connect  # noqa: E402
from citecheck.extract import build_lexicon  # noqa: E402
from citecheck.llm import CachingClient, client_from_env  # noqa: E402
from citecheck.report import build_report, estimate_cost  # noqa: E402


def briefs() -> list[tuple[str, str, str]]:
    out = [("sample", p.stem, p.read_text(encoding="utf-8")) for p in sorted((ROOT / "samples").glob("[0-9]*.txt"))]
    for p in sorted((ROOT / "eval" / "ai_briefs" / "raw").glob("*.json")):
        out.append(("ai_brief", p.stem, json.loads(p.read_text(encoding="utf-8"))["brief"]))
    return out


def summary(rows: list[dict]) -> dict:
    def col(k):
        return [r[k] for r in rows]
    s = {"briefs": len(rows), "citations": sum(col("citations")),
         "seconds_total": round(sum(col("seconds")), 1),
         "seconds_median": round(statistics.median(col("seconds")), 2),
         "seconds_max": round(max(col("seconds")), 2),
         "api_calls": sum(col("api_calls")), "input_tokens": sum(col("input_tokens")),
         "output_tokens": sum(col("output_tokens"))}
    s["input_tokens_per_brief"] = round(s["input_tokens"] / len(rows))
    s["output_tokens_per_brief"] = round(s["output_tokens"] / len(rows))
    cost = estimate_cost(s["input_tokens"], s["output_tokens"])
    s["cost_usd_total"] = cost
    s["cost_usd_per_brief"] = None if cost is None else round(cost / len(rows), 4)
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    if a.db.resolve() == (ROOT / "data" / "citecheck.db").resolve():
        sys.exit("請用資料庫的複本（這個程式會刪除複本中的裁判整理結果）。")
    raw = sqlite3.connect(a.db)
    raw.execute("DELETE FROM judgment_prep")
    raw.execute("DELETE FROM quoted_sentences")
    raw.commit()
    raw.close()
    cache = a.out / "llm_cache"
    shutil.rmtree(cache, ignore_errors=True)
    a.out.mkdir(parents=True, exist_ok=True)

    base = client_from_env()
    con = connect(a.db)
    lex = build_lexicon(con, ROOT / "data" / "law_aliases.json", ROOT / "data" / "case_words_tps_civil.json")
    rows = []
    for run in ("first", "cached"):
        for kind, name, text in briefs():
            client = CachingClient(base, base.model, cache)
            r = build_report(text, name, con, lex, client)
            st = r.stats
            rows.append({"run": run, "kind": kind, "brief": name, "chars": len(text),
                         "citations": len(r.statutes) + len(r.judgments) + len(r.other_authorities),
                         "seconds": round(st.seconds, 2), "api_calls": st.api_calls, "cache_hits": st.cache_hits,
                         "prep_new": st.prep_new, "input_tokens": st.input_tokens,
                         "output_tokens": st.output_tokens})
            print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
    result = {"model": base.model, "rows": rows, "summary": {}}
    for run in ("first", "cached"):
        for kind in ("sample", "ai_brief"):
            sel = [r for r in rows if r["run"] == run and r["kind"] == kind]
            result["summary"][f"{run}/{kind}"] = summary(sel)
    (a.out / "cost.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.rmtree(cache, ignore_errors=True)
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
