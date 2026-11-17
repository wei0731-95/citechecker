"""Find a judgment from a case number or a JID typed by a person (SPEC_V4 I6, W1)."""
import re
import sqlite3
from dataclasses import dataclass

from .extract import Lexicon, extract_full
from .normalize import normalize

# Messages when nothing matches (docs/REVIEW_V5.md problem 1). Coverage wording is the report's (SPEC_V2 11.3).
NOT_FOUND_MESSAGE = "在最高法院民事裁判的公開資料中查不到這個字號。"
LOOKUP_EMPTY = "請輸入最高法院民事裁判的字號，例如 115年度台上字第114號。"
LOOKUP_UNPARSED = "看不出這是哪一件裁判的字號。請輸入最高法院民事裁判的字號，例如 115年度台上字第114號。"
_JID = re.compile(r"^([A-Z]{4}),(\d+),([^,]+),(\d+),")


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


def not_found_message(con: sqlite3.Connection, lex: Lexicon, q: str) -> str:
    """Why resolve() found nothing, worded like the report: empty / unreadable input, a year the data does not
    cover yet, outside the scope, or a genuinely unknown number in a covered year."""
    from .models import JudgmentStatus
    from .report import ZH
    from .verify import verify_judgment

    q = (q or "").strip()
    if not q:
        return LOOKUP_EMPTY
    m = _JID.match(q)
    if m and m.group(1) != "TPSV":                       # another court, or the criminal division
        return ZH["JUDGMENT"]["OUT_OF_SCOPE"]
    text = f"最高法院{m.group(2)}年度{m.group(3)}字第{m.group(4)}號" if m else q
    c = next((c for c in extract_full(normalize(text), lex).judgments
              if c.year is not None and c.case_word and c.case_no is not None), None)
    if c is None:
        return LOOKUP_UNPARSED
    c = verify_judgment(c, con, lex)
    if c.status in (JudgmentStatus.DATA_NOT_COVERED, JudgmentStatus.OUT_OF_SCOPE):
        return ZH["JUDGMENT"][c.status.value]
    msg = NOT_FOUND_MESSAGE
    if getattr(c, "latest_year_note", False):
        msg += ZH["NOTES"]["latest_year_note"]
    return msg
