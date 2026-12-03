"""SPEC_V6 Phase 3.3: build eval/testset_quote.jsonl from eval/testset_v2.jsonl. Gold set by construction.

- verbatim: a gold_passage piece put in quotes (EXACT), or the whole passage with its "…" (ELLIPSIS)
- rewritten: the brief's own wording of the holding (written by AI, not copied) put in quotes (NOT_FOUND)
- close: a verbatim piece with one character changed (CLOSE)
Run: python eval/make_quote_testset.py
"""
import json
import re

rows = [json.loads(l) for l in open("eval/testset_v2.jsonl", encoding="utf-8")]
picked = []
for r in rows:
    if r["category"] != "A" or len(r["citations"]) != 1:
        continue
    c = r["citations"][0]
    if c["type"] == "JUDGMENT" and c.get("gold_l2") == "COURT_HOLDING" and c.get("gold_passage"):
        picked.append((r, c))
picked = picked[:12]
out = []


def cite(c):
    return re.sub(r"\*\*", "", c["raw"])


def claim(r, c):
    t = r["brief_text"].replace("**", "")
    t = t.split(cite(c))[0]
    return re.sub(r"^(按|又|而|查)", "", t).strip("，。 ")


def piece(gp):
    return max(re.split(r"…+", gp), key=len).strip("，。 ")


for n, (r, c) in enumerate(picked):
    kind = ["exact", "exact", "exact", "ellipsis", "ellipsis", "rewrite", "rewrite", "rewrite", "rewrite", "rewrite",
            "close", "close"][n]
    if kind == "ellipsis" and "…" not in c["gold_passage"]:
        kind = "exact"
    if kind == "exact":
        q, gold = piece(c["gold_passage"]), "EXACT"
    elif kind == "ellipsis":
        q, gold = c["gold_passage"], "ELLIPSIS"
    elif kind == "rewrite":
        q, gold = claim(r, c), "NOT_FOUND"
    else:
        p = piece(c["gold_passage"])
        i = len(p) // 2
        q, gold = p[:i] + ("甲" if p[i] != "甲" else "乙") + p[i + 1:], "CLOSE"
    brief = (f"按「{q}」，{cite(c)}意旨參照。" if n % 2 == 0 else f"{cite(c)}謂：「{q}」。")
    out.append({"id": f"Q{n + 1:02d}", "category": "Q", "source_item": r["id"], "kind": kind, "brief_text": brief,
                "citations": [{"type": "JUDGMENT", "raw": cite(c), "gold_status": "FOUND", "gold_jid": c["gold_jid"],
                               "gold_quote": gold}],
                "annotators": ["construction"]})
with open("eval/testset_quote.jsonl", "w", encoding="utf-8") as f:
    for o in out:
        f.write(json.dumps(o, ensure_ascii=False) + "\n")
print(len(out), [o["citations"][0]["gold_quote"] for o in out])
