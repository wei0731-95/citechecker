"""SPEC_V6 Phase 3: text inside the brief's quotation marks, checked word for word (no AI)."""
import json

import pytest

from citecheck.db import connect, set_meta
from citecheck.extract import Lexicon, extract_full
from citecheck.models import QuoteStatus as Q
from citecheck.normalize import normalize
from citecheck.quote_check import attach_quotes, check_quote, diff_pieces, find_quotes
from citecheck.report import build_report, level_of, render_html

from test_phase_f import FULL, add_judgment

LEX = Lexicon({"民法": "民法"}, {}, {"台上"})
CITE = "最高法院115年度台上字第7號判決"


@pytest.fixture()
def con(tmp_path):
    c = connect(tmp_path / "t.db")
    add_judgment(c, "TPSV,115,台上,7,20260101,1")
    c.execute("INSERT INTO laws(law_name, modified_date) VALUES('民法','2025')")
    c.execute("INSERT INTO articles VALUES('民法','184','因故意或過失，不法侵害他人之權利者，負損害賠償責任。')")
    set_meta(c, "months_imported", json.dumps(["202601", "202602"]))
    c.commit()
    return c


def quotes_of(brief):
    r = extract_full(normalize(brief), LEX)
    return {c.raw: c.quoted_text for c in [*r.statutes, *r.judgments]}


# ------------------------------------------------------------------ 3.1 finding and attributing quotes
def test_find_quotes_keeps_the_outer_quote_and_skips_short_ones():
    t = "謂：「甲說『乙乙乙乙乙乙乙乙乙乙』，丙丙丙。」另「短短」。"
    (s, e), = find_quotes(t)
    assert t[s:e] == "甲說『乙乙乙乙乙乙乙乙乙乙』，丙丙丙。"


def test_quote_right_after_the_citation():
    q = quotes_of(f"{CITE}謂：「出賣人就買賣標的物有瑕疵時應負擔保責任」，本件亦同。")
    assert q[CITE] == "出賣人就買賣標的物有瑕疵時應負擔保責任"


def test_quote_right_before_the_citation():
    q = quotes_of(f"按「出賣人就買賣標的物有瑕疵時應負擔保責任」（{CITE}意旨參照）。")
    assert q[CITE] == "出賣人就買賣標的物有瑕疵時應負擔保責任"


def test_quote_in_another_sentence_is_not_attributed():
    q = quotes_of(f"兩造約定「出賣人就買賣標的物有瑕疵時應負擔保責任」。又{CITE}意旨參照。")
    assert q[CITE] is None


def test_a_quote_goes_to_one_citation_and_after_wins():
    brief = f"民法第184條規定：「因故意或過失，不法侵害他人之權利者，負損害賠償責任」（{CITE}參照）。"
    q = quotes_of(brief)
    assert q["民法第184條"].startswith("因故意") and q[CITE] is None


def test_longest_of_several_quotes_is_kept():
    q = quotes_of(f"{CITE}謂：「買受人應負舉證責任之情形甚多」、「出賣人就買賣標的物有瑕疵時應負擔保責任」。")
    assert q[CITE] == "出賣人就買賣標的物有瑕疵時應負擔保責任"


def test_attach_quotes_ignores_far_quotes():
    text = normalize(f"{CITE}" + "，" * 50 + "「出賣人就買賣標的物有瑕疵時應負擔保責任」")
    r = extract_full(text, LEX)
    attach_quotes(text, r.judgments)
    assert r.judgments[0].quoted_text is None


# ------------------------------------------------------------------ 3.2 checking
SRC = FULL


@pytest.mark.parametrize("quote", ["出賣人就買賣標的物有瑕疵時應負擔保責任",
                                   "按出賣人就買賣標的物有瑕疵時應負擔保責任。原審雖認契約有效"])
def test_exact(quote):
    assert check_quote(quote, SRC)[0] == Q.EXACT


def test_width_space_and_punctuation_differences_count_as_exact():
    assert check_quote("本件被上訴人主張:伊與上訴人訂立買賣契約,上訴人未依約履行", SRC)[0] == Q.EXACT
    assert check_quote("本件上訴為無理由。中華民國115年3月31日", SRC)[0] == Q.EXACT      # spaces in the file


@pytest.mark.parametrize("quote", ["出賣人就買賣標的物有瑕疵時……應負擔保責任",
                                   "買受人主張瑕疵者...應就瑕疵負舉證責任。本件被上訴人已舉證"])
def test_ellipsis(quote):
    assert check_quote(quote, SRC)[0] == Q.ELLIPSIS


def test_ellipsis_pieces_out_of_order_are_not_ellipsis():
    assert check_quote("應負擔保責任……出賣人就買賣標的物有瑕疵時", SRC)[0] != Q.ELLIPSIS


@pytest.mark.parametrize("quote", ["出賣人就買賣標的物有瑕疵時須負擔保責任",
                                   "買受人主張瑕疵者，應就瑕疵負擔舉證責任"])
def test_close(quote):
    status, sim, nearest = check_quote(quote, SRC)
    assert status == Q.CLOSE and 0.85 <= sim < 1 and nearest


@pytest.mark.parametrize("quote", ["法院應依職權調查當事人間之所有爭議事項",
                                   "出賣人無須就買賣標的物之任何瑕疵負責，買受人亦不得解除契約"])
def test_not_found_gives_the_nearest_passage(quote):
    status, sim, nearest = check_quote(quote, SRC)
    assert status == Q.NOT_FOUND and sim < 0.85 and nearest


def test_not_run_without_source():
    assert check_quote("出賣人就買賣標的物有瑕疵時應負擔保責任", "")[0] == Q.NOT_RUN


def test_diff_marks_changed_characters():
    d = diff_pieces("出賣人須負擔保責任", "出賣人應負擔保責任")
    assert ("del", "須") in d and ("ins", "應") in d


# ------------------------------------------------------------------ in the report
def test_not_found_quote_makes_a_green_judgment_at_least_notice(con):
    brief = f"{CITE}謂：「法院應依職權調查當事人間之所有爭議事項」。"
    r = build_report(brief, "x", con, LEX)
    j = r.judgments[0]
    assert j.quote_status == Q.NOT_FOUND and level_of(j) == "notice"
    html = render_html(r)
    assert "引號內的文字在判決原文中找不到完全相同的句子" in html and "原文中最相近的一段" in html
    for word in ("錯誤", "捏造", "偽造"):
        assert word not in html.split("引號內的文字")[1][:200]


def test_exact_quote_keeps_level_and_says_so(con):
    r = build_report(f"{CITE}謂：「出賣人就買賣標的物有瑕疵時應負擔保責任」。", "x", con, LEX)
    j = r.judgments[0]
    assert j.quote_status == Q.EXACT and level_of(j) == "unknown"      # content not compared (no AI)
    assert "找得到完全相同的句子" in render_html(r)


def test_close_quote_shows_strike_and_underline(con):
    r = build_report(f"{CITE}謂：「出賣人就買賣標的物有瑕疵時須負擔保責任」。", "x", con, LEX)
    html = render_html(r)
    assert r.judgments[0].quote_status == Q.CLOSE and level_of(r.judgments[0]) == "notice"
    assert "<del>須</del>" in html and "<ins>應</ins>" in html


def test_statute_quote_is_checked_against_the_article(con):
    r = build_report("民法第184條規定：「因故意或過失不法侵害他人之權利者，應負損害賠償責任」。", "x", con, LEX)
    s = r.statutes[0]
    assert s.quote_status == Q.CLOSE
    assert "本工具只有現行條文" in render_html(r)
    r2 = build_report("民法第184條規定：「因故意或過失，不法侵害他人之權利者，負損害賠償責任」。", "x", con, LEX)
    assert r2.statutes[0].quote_status == Q.EXACT


def test_quote_of_a_judgment_not_found_is_not_run(con):
    r = build_report("最高法院115年度台上字第99999號判決謂：「出賣人就買賣標的物有瑕疵時應負擔保責任」。", "x", con, LEX)
    assert r.judgments[0].quoted_text and r.judgments[0].quote_status == Q.NOT_RUN
