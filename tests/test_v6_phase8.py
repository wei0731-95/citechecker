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
