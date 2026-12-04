"""SPEC_V6 Phase 8: found while building the demo briefs from real AI output (gpt-4o wrote 《民法》第490條)."""
import pytest

from citecheck.extract import Lexicon, extract_full
from citecheck.normalize import normalize, normalize_with_map

LEX = Lexicon({"民法": "民法", "民事訴訟法": "民事訴訟法"}, {}, {"台上"})


@pytest.mark.parametrize("text,expected", [
    ("依據《民法》第490條規定", "依據民法第490條規定"),
    ("依〈民事訴訟法〉第277條", "依民事訴訟法第277條"),
    ("《民法》 第一百八十四條", "民法 第184條"),
])
def test_title_marks_around_a_law_name_are_dropped(text, expected):
    assert normalize(text) == expected


@pytest.mark.parametrize("text", ["參閱《民法總則》一書第3版", "《紅樓夢》第三回", "《民法》之規定"])
def test_other_title_marks_stay(text):
    assert "《" in normalize(text)


def test_the_citation_points_at_the_original_text():
    raw = "依據《民法》第490條規定，承攬人得請求報酬。"
    text, ranges = normalize_with_map(raw)
    statutes = extract_full(text, LEX).statutes
    assert [s.law_name for s in statutes] == ["民法"] and statutes[0].article == "490"
    s = statutes[0].span
    a, b = ranges[s.start][0], ranges[s.end - 1][1]
    assert raw[a:b] == "《民法》第490條"


# ------------------------------------------------------------------ 判決 written, 裁定 found
# Found after importing 2022-09..2023-06: gpt-4o cited 111台上2470 as a 民事判決; it is a 裁定.
def _kind_report(tmp_path, written, stored):
    import json as _json

    from citecheck.db import connect, set_meta
    from citecheck.report import build_report, describe, render_html
    from test_phase_f import FULL, add_judgment
    c = connect(tmp_path / "t.db")
    add_judgment(c, "TPSV,115,台上,7,20260101,1", full=FULL, kind=stored)
    set_meta(c, "months_imported", _json.dumps(["202601", "202602"]))
    c.commit()
    lex = Lexicon({"民法": "民法"}, {}, {"台上"})
    r = build_report(f"最高法院115年度台上字第7號民事{written}意旨參照。", "x", c, lex)
    return r, describe(r.judgments[0]), render_html(r)


def test_written_kind_differs_from_the_found_kind(tmp_path):
    r, (level, _, notes), html = _kind_report(tmp_path, "判決", "裁定")
    assert r.judgments[0].found_doc_kind == "裁定"
    assert "書狀寫的是「判決」，但這個字號在資料中是「裁定」。" in notes
    assert "第 7 號　裁定" in html                       # the detail row shows what was found


def test_same_kind_has_no_note(tmp_path):
    _, (_, _, notes), html = _kind_report(tmp_path, "判決", "判決")
    assert not any("資料中是" in n for n in notes) and "第 7 號　判決" in html
