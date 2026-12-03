"""SPEC_V6 Phase 7.3: a smaller database (all laws + the judgments of some case years) that others can
try without downloading the raw judgment packages."""
import json
import sqlite3
from pathlib import Path

from .db import connect, set_meta
from .index import build_fts

_BY_JID = ("segments", "passages", "quoted_sentences", "judgment_prep", "judgment_issues")


def export_demo_db(src: Path, out: Path, years: list[int]) -> dict:
    out = Path(out)
    if out.resolve() == Path(src).resolve():
        raise ValueError("輸出檔不能是來源資料庫")
    if out.exists():
        out.unlink()
    connect(src).close()                                  # make sure the source is a current-schema database
    s = sqlite3.connect(src)
    d = sqlite3.connect(out)
    s.backup(d)
    s.close()
    marks = ",".join("?" * len(years))
    d.execute(f"DELETE FROM judgments WHERE year NOT IN ({marks})", years)
    for table in _BY_JID:
        d.execute(f"DELETE FROM {table} WHERE jid NOT IN (SELECT jid FROM judgments)")
    months = [r[0] for r in d.execute(
        "SELECT DISTINCT month FROM judgments WHERE month IS NOT NULL ORDER BY month")]
    set_meta(d, "months_imported", json.dumps(months))
    row = d.execute("SELECT MIN(year), MAX(year), MIN(date), MAX(date) FROM judgments").fetchone()
    for k, v in zip(("year_min", "year_max", "date_min", "date_max"), row):
        set_meta(d, k, "" if v is None else str(v))
    d.commit()
    fts = build_fts(d)
    d.execute("VACUUM")
    n = d.execute("SELECT COUNT(*) FROM judgments").fetchone()[0]
    d.close()
    return {"judgments": n, "months": months, "fts_passages": fts, "bytes": out.stat().st_size}
