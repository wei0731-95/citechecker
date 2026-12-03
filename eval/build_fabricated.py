"""SPEC_V6 Phase 5.1: fabricated-citation stress test. Gold set by construction, no AI, no annotator.

Judgments: 200 real Supreme Court civil case numbers from fully covered years, and 200 variants
(number +-1..50, 台上<->台抗, year +-1 inside the covered years) that the database has 0 rows for.
Statutes: 200 real articles, 200 articles that do not exist (past the law's last article, or a
「之N」 that does not exist), 100 paragraphs / subparagraphs past the end of the article.
Each goes into one of 5 sentence templates (incl. full-width digits, Chinese numerals, Markdown).

Run in Docker from the project root:  python eval/build_fabricated.py
Writes eval/testset_fabricated.jsonl and eval/results_fabricated/{metrics.json,errors.csv}.
"""
import csv
import json
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, "src")
from citecheck.db import connect                                   # noqa: E402
from citecheck.evaluate import with_ci                             # noqa: E402
from citecheck.extract import build_lexicon                        # noqa: E402
from citecheck.report import build_report, describe                # noqa: E402
from citecheck.verify import covered_years, imported_months        # noqa: E402

SEED = 20261203
N = 200
OUT = Path("eval/results_fabricated")
DIG = "〇一二三四五六七八九"


def cn(n: int) -> str:
    """184 -> 一百八十四, 1005 -> 一千零五, 114 -> 一百十四."""
    if n == 0:
        return "零"
    out, zero = "", False
    for value, unit in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
        d = n // value % 10
        if d:
            if zero:
                out += "零"
                zero = False
            out += ("" if (unit == "十" and d == 1 and not out) else DIG[d]) + unit
        elif out:
            zero = True
    return out


def full(s: str) -> str:
    return "".join(chr(ord(c) + 0xFEE0) if c.isdigit() else c for c in s)


J_TEMPLATES = [
    lambda y, w, n: f"按出賣人應負瑕疵擔保責任，最高法院{y}年度{w}字第{n}號民事判決意旨參照。",
    lambda y, w, n: f"又當事人主張有利於己之事實者，應負舉證責任（最高法院{full(str(y))}年度{w}字第{full(str(n))}號民事判決參照）。",
    lambda y, w, n: f"此有最高法院{cn(y)}年度{w}字第{cn(n)}號民事裁判可資參照。",
    lambda y, w, n: f"- 依**最高法院{y}年度{w}字第{n}號判決**意旨，契約解除後應回復原狀。",
    lambda y, w, n: f"最高法院{y}年度{w}字第{n}號判決亦同此旨。",
]


def art_words(article: str) -> tuple[str, str]:
    a, _, b = article.partition("-")
    return a, b


S_TEMPLATES = [
    lambda law, a, b, tail: f"依{law}第{a}條{'之' + b if b else ''}{tail}規定，原告得請求之。",
    lambda law, a, b, tail: f"按{law}第{full(a)}條{'之' + full(b) if b else ''}{tail}定有明文。",
    lambda law, a, b, tail: f"按{law}第{cn(int(a))}條{'之' + cn(int(b)) if b else ''}{tail}規定甚明。",
    lambda law, a, b, tail: f"- **{law}第{a}條{'之' + b if b else ''}{tail}**：相關規定。",
    lambda law, a, b, tail: f"參照{law}第{a}條{'之' + b if b else ''}{tail}。",
]
_KUAN = re.compile(r"^[一二三四五六七八九十]+、")


def build(con, rng):
    covered = sorted(covered_years(imported_months(con)))
    rows = con.execute("SELECT year, case_word, case_no FROM judgments WHERE year IN (%s) AND case_word IN ('台上','台抗')"
                       % ",".join("?" * len(covered)), covered).fetchall()
    have = {(y, w, n) for y, w, n in con.execute("SELECT year, case_word, case_no FROM judgments")}
    rng.shuffle(rows)
    items = []
    for y, w, n in rows[:N]:
        items.append({"kind": "judgment_real", "cite": (y, w, n), "gold": "FOUND"})
    fakes = []
    for y, w, n in rows[N:]:
        how = rng.choice(["number", "word", "year"])
        if how == "number":
            v = (y, w, max(1, n + rng.choice([-1, 1]) * rng.randint(1, 50)))
        elif how == "word":
            v = (y, "台抗" if w == "台上" else "台上", n)
        else:
            others = [c for c in covered if c != y]
            if not others:
                continue
            v = (rng.choice(others), w, n)
        if v not in have and v not in {f["cite"] for f in fakes}:
            fakes.append({"kind": f"judgment_fake_{how}", "cite": v, "gold": "NOT_FOUND"})
        if len(fakes) == N:
            break
    items += fakes

    laws = [r[0] for r in con.execute("SELECT law_name FROM laws WHERE repealed=0 AND (effective_note IS NULL OR effective_note='')")]
    arts = {}
    for law, art, text in con.execute("SELECT law_name, article, text FROM articles"):
        arts.setdefault(law, {})[art] = text
    laws = [l for l in laws if len(arts.get(l, {})) >= 5]
    real, fake, struct = [], [], []
    while len(real) < N:
        law = rng.choice(laws)
        art = rng.choice(sorted(arts[law]))
        if "刪除" in arts[law][art][:6]:
            continue
        real.append({"kind": "statute_real", "law": law, "article": art, "tail": "", "gold": "FOUND"})
    while len(fake) < N:
        law = rng.choice(laws)
        mains = [int(a.split("-")[0]) for a in arts[law]]
        if rng.random() < 0.5:
            art = str(max(mains) + rng.randint(1, 50))
        else:
            base = rng.choice(mains)
            k = rng.randint(1, 9)
            art = f"{base}-{k}"
        if art in arts[law] or any(f["law"] == law and f["article"] == art for f in fake):
            continue
        fake.append({"kind": "statute_fake", "law": law, "article": art, "tail": "", "gold": "NOT_FOUND"})
    tries = 0
    while len(struct) < N // 2 and tries < 100000:      # B1 checks 項／款 for 民法 only (STATUTE_DEEP_CHECK_LAWS)
        tries += 1
        law = "民法"
        art = rng.choice(sorted(arts[law]))
        lines = [x.strip() for x in arts[law][art].split("\n") if x.strip()]
        if "刪除" in lines[0][:6]:
            continue
        kuan = [x for x in lines if _KUAN.match(x)]
        if not kuan and len(struct) % 2 == 0:
            tail = f"第{len(lines) + rng.randint(1, 3)}項"                       # paragraph past the end
        elif kuan and lines[0].endswith("：") and len(lines) == len(kuan) + 1 and len(struct) % 2 == 1:
            tail = f"第1項第{len(kuan) + rng.randint(1, 3)}款"                   # subparagraph past the end
        else:
            continue
        struct.append({"kind": "statute_structure", "law": law, "article": art, "tail": tail, "gold": "NOT_FOUND"})
    items += real + fake + struct
    for i, it in enumerate(items):
        t = i % 5
        if it["kind"].startswith("judgment"):
            y, w, n = it["cite"]
            it["brief_text"] = J_TEMPLATES[t](y, w, n)
        else:
            a, b = art_words(it["article"])
            it["brief_text"] = S_TEMPLATES[t](it["law"], a, b, it["tail"])
        it["template"] = t
        it["id"] = f"X{i + 1:04d}"
    return items


def rate(num, den):
    return {"num": num, "den": den, "rate": round(num / den, 4) if den else None}


def main():
    rng = random.Random(SEED)
    con = connect()
    lex = build_lexicon(con, Path("data/law_aliases.json"), Path("data/case_words_tps_civil.json"))
    items = build(con, rng)
    with open("eval/testset_fabricated.jsonl", "w", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps({k: v for k, v in it.items()}, ensure_ascii=False) + "\n")
    groups: dict[str, dict] = {}
    errors = []
    for it in items:
        r = build_report(it["brief_text"], it["id"], con, lex)
        cites = r.judgments if it["kind"].startswith("judgment") else r.statutes
        g = groups.setdefault(it["kind"], {"n": 0, "extracted": 0, "check": 0, "flagged": 0, "status": {}})
        g["n"] += 1
        if len(cites) != 1:
            errors.append({**{k: it[k] for k in ("id", "kind", "brief_text", "gold")}, "system": f"{len(cites)} citations"})
            continue
        c = cites[0]
        g["extracted"] += 1
        level = describe(c)[0]
        g["status"][c.status.value] = g["status"].get(c.status.value, 0) + 1
        g["check"] += level == "check"
        g["flagged"] += level in ("check", "notice")
        wrong = (level == "check") != (it["gold"] == "NOT_FOUND") or (it["gold"] == "FOUND" and c.status.value != "FOUND")
        if wrong:
            errors.append({**{k: it[k] for k in ("id", "kind", "brief_text", "gold")}, "system": f"{c.status.value}/{level}"})

    def agg(prefix):
        gs = [g for k, g in groups.items() if k.startswith(prefix)]
        return {k: sum(g[k] for g in gs) for k in ("n", "extracted", "check", "flagged")}

    jr, jf = groups["judgment_real"], agg("judgment_fake")
    sr, sf, ss = groups["statute_real"], groups["statute_fake"], groups["statute_structure"]
    civil = [it for it in items if it["kind"].startswith("judgment_fake") and it["template"] in (0, 1, 2)]
    civil_red = sum(1 for it in civil if it["id"] not in {e["id"] for e in errors})
    metrics = {
        "judgment_fake_red_when_civil_written": rate(civil_red, len(civil)),
        "seed": SEED, "covered_years": sorted(covered_years(imported_months(con))),
        "judgment_fake_red": rate(jf["check"], jf["n"]),
        "judgment_fake_flagged": rate(jf["flagged"], jf["n"]),
        "judgment_real_false_red": rate(jr["check"], jr["n"]),
        "judgment_real_found": rate(jr["status"].get("FOUND", 0), jr["n"]),
        "statute_fake_red": rate(sf["check"], sf["n"]),
        "statute_structure_red": rate(ss["check"], ss["n"]),
        "statute_real_false_red": rate(sr["check"], sr["n"]),
        "statute_real_found": rate(sr["status"].get("FOUND", 0), sr["n"]),
        "groups": groups,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "metrics.json").write_text(json.dumps(with_ci(metrics), ensure_ascii=False, indent=2), encoding="utf-8")
    with open(OUT / "errors.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "kind", "brief_text", "gold", "system"])
        w.writeheader()
        w.writerows(errors)
    for k, v in metrics.items():
        if isinstance(v, dict) and "rate" in v:
            print(f"{k}: {v['num']}/{v['den']} = {v['rate']}")
    print("groups:", json.dumps(groups, ensure_ascii=False))
    print("errors:", len(errors))


if __name__ == "__main__":
    main()
