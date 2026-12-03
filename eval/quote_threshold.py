"""SPEC_V6 Phase 3.2: similarity of exact / 1-3 changed chars / 20% changed / other-judgment quotes.

Run in Docker from the project root: python eval/quote_threshold.py (needs data/citecheck.db)."""
import json, random, sqlite3, statistics, sys
sys.path.insert(0, "src")
from citecheck.quote_check import check_quote, norm, _ELLIPSIS
random.seed(7)
con = sqlite3.connect("data/citecheck.db")
rows = [json.loads(l) for l in open("eval/testset_v2.jsonl", encoding="utf-8")]
items = []
for r in rows:
    for c in r["citations"]:
        if c.get("gold_passage") and c.get("gold_jid"):
            items.append((c["gold_jid"], c["gold_passage"]))
jids = [j for (j,) in con.execute("select jid from judgments")]
res = {"exact": [], "change1": [], "change2": [], "change3": [], "change20pct": [], "other": []}
statuses = {k: {} for k in res}
def mutate(s, k):
    s = list(s); pos = random.sample([i for i, ch in enumerate(s) if '\u4e00' <= ch <= '\u9fff'], k)
    for p in pos: s[p] = random.choice("甲乙丙丁戊己庚辛壬癸東西南北春夏秋冬")
    return "".join(s)
for jid, gp in items:
    full = con.execute("select full_text from judgments where jid=?", (jid,)).fetchone()[0]
    piece = max(_ELLIPSIS.split(gp), key=len).strip()[:60]
    if len(piece) < 15: continue
    variants = {"exact": piece, "change1": mutate(piece, 1), "change2": mutate(piece, 2), "change3": mutate(piece, 3),
                "change20pct": mutate(piece, max(4, len(piece)//5))}
    other = con.execute("select full_text from judgments where jid=?", (random.choice(jids),)).fetchone()[0]
    o = norm(other); st = random.randrange(len(o)//5, max(len(o)//5+1, len(o)*3//5))
    variants["other"] = o[st:st+len(piece)]
    for k, q in variants.items():
        s, r, near = check_quote(q, full)
        if k == "other" and r > 0.5: print("OUTLIER", q, "|", near)
        res[k].append(r); statuses[k][s.value] = statuses[k].get(s.value, 0) + 1
print("n =", len(res["exact"]))
for k, v in res.items():
    v = sorted(v)
    print(f"{k:12s} min {v[0]:.3f}  p10 {v[len(v)//10]:.3f}  median {statistics.median(v):.3f}  max {v[-1]:.3f}  status {statuses[k]}")
for t in (0.5, 0.8, 0.85, 0.9):
    print(t, {k: sum(x >= t for x in v) for k, v in res.items()})
