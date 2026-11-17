"""Find a judgment from a case number or a JID typed by a person (SPEC_V4 I6, W1)."""
import sqlite3
from dataclasses import dataclass

from .extract import Lexicon, extract_full
from .normalize import normalize


@dataclass
class Found:
    jid: str
    year: int
    case_word: str
    case_no: int
    doc_kind: str
    date: str | None

    @property
    def display(self) -> str:
        return f"{self.year}年度{self.case_word}字第{self.case_no}號{self.doc_kind}"


_COLS = "jid, year, case_word, case_no, doc_kind, date"


def resolve(con: sqlite3.Connection, lex: Lexicon, q: str, kind: str | None = None) -> list[Found]:
    """All judgments matching q (a JID, or text such as 「115年度台上字第114號」); [] when none."""
    q = (q or "").strip()
    if not q:
        return []
    rows = con.execute(f"SELECT {_COLS} FROM judgments WHERE jid=?", (q,)).fetchall()
    if not rows:
        for c in extract_full(normalize(q), lex).judgments:
            if c.year is None or c.case_word is None or c.case_no is None:
                continue
            rows = con.execute(f"SELECT {_COLS} FROM judgments WHERE year=? AND case_word=? AND case_no=? "
                               "ORDER BY doc_kind, jid", (c.year, c.case_word, c.case_no)).fetchall()
            if rows:
                break
    out = [Found(*r) for r in rows]
    return [f for f in out if kind is None or f.doc_kind == kind]
