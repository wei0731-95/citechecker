"""SPEC_V6 Phase 4: pre-amendment statutes, 判例／決議 note, 不公開裁判 note."""
import json

import pytest

from citecheck.db import connect, set_meta
from citecheck.extract import Lexicon, extract_full
from citecheck.llm import MockClient
from citecheck.models import QuoteStatus, StatuteL2Label
from citecheck.normalize import normalize
from citecheck.report import ZH, build_report, describe, render_html

LEX = Lexicon({"民法": "民法", "民事訴訟法": "民事訴訟法", "法院組織法": "法院組織法"}, {}, {"台上"})


@pytest.fixture()
def con(tmp_path):
    c = connect(tmp_path / "t.db")
    for law in ("民法", "民事訴訟法", "法院組織法"):
        c.execute("INSERT INTO laws(law_name, modified_date) VALUES(?, '2025')", (law,))
    c.executemany("INSERT INTO articles VALUES('民法',?,?)",
                  [("12", "滿十八歲為成年。"), ("13", "未滿七歲之未成年人，無行為能力。"), ("184", "因故意或過失，不法侵害他人之權利者，負損害賠償責任。")])
    c.execute("INSERT INTO articles VALUES('法院組織法','57-1','未經前項規定停止適用之判例，其效力與未經選編為判例之最高法院裁判相同。')")
    set_meta(c, "months_imported", json.dumps(["202601", "202602"]))
    c.commit()
    return c


def flags(brief):
    r = extract_full(normalize(brief), LEX)
    return [(s.raw, s.pre_amendment) for s in r.statutes]


# ------------------------------------------------------------------ 4.1
@pytest.mark.parametrize("brief", [
    "依修正前民法第12條規定，滿二十歲為成年。",
    "依112年1月1日修正施行前民法第12條規定，滿二十歲為成年。",
    "依民國97年5月23日修正前之民法第12條規定。",
    "依九十二年修正前民法第12條規定。",
    "依修法前民法第12條規定。",
])
def test_pre_amendment_forms(brief):
    assert flags(brief)[0][1] is True


def test_current_law_is_not_pre_amendment():
    assert flags("依民法第12條規定，滿十八歲為成年。") == [("民法第12條", False)]


def test_following_articles_of_the_same_old_law_inherit():
    f = flags("依修正前民法第12條、第13條及民法第184條規定。")
    assert [x[1] for x in f] == [True, True, False]
    assert [x[1] for x in flags("依修正前民法第12條及同法第13條規定。")] == [True, True]


def test_pre_amendment_is_not_compared_and_says_so(con):
    m = MockClient([])
    r = build_report("依修正前民法第12條規定，滿二十歲為成年。", "x", con, LEX, m)
    s = r.statutes[0]
    assert s.status.value == "FOUND" and s.l2_label == StatuteL2Label.NOT_RUN and m.calls == []
    level, text, _ = describe(s)
    assert level == "ok" and "修正前的條文" in text and "沿革" in text


def test_pre_amendment_quote_is_not_compared_with_current_text(con):
    r = build_report("修正前民法第12條規定：「滿二十歲為成年，未成年人應受監護」。", "x", con, LEX)
    assert r.statutes[0].quoted_text and r.statutes[0].quote_status == QuoteStatus.NOT_RUN


def test_missing_pre_amendment_article_is_notice_not_red(con):
    r = build_report("依修正前民法第999條規定。", "x", con, LEX)
    level, _, notes = describe(r.statutes[0])
    assert level == "notice" and ZH["NOTES"]["pre_amendment"] in notes
    r2 = build_report("依民法第999條規定。", "x", con, LEX)
    assert describe(r2.statutes[0])[0] == "check"


# ------------------------------------------------------------------ 4.2 / 4.3
def test_precedent_note_on_判例_and_決議(con):
    r = build_report("最高法院72年台上字第85號判例意旨參照。又最高法院77年度第9次民事庭會議決議參照。", "x", con, LEX)
    html = render_html(r)
    assert html.count("大法庭制度取代") == 2
    assert "法院組織法第 57 條之 1" in html


def test_the_report_own_citation_is_found(con):
    r = build_report("依法院組織法第57條之1規定。", "x", con, LEX)
    assert r.statutes[0].status.value == "FOUND"


def test_not_public_note_on_not_found(con):
    r = build_report("最高法院115年度台上字第99999號民事判決意旨參照。", "x", con, LEX)
    assert r.judgments[0].status.value == "NOT_FOUND_IN_SCOPE"
    assert ZH["NOTES"]["not_public"] in describe(r.judgments[0])[2]
