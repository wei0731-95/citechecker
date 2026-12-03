"""SPEC_V6 Phase 5.1 side fix: 「…號民事裁判」 states the domain (found by eval/build_fabricated.py)."""
from citecheck.extract import Lexicon, extract_full
from citecheck.normalize import normalize

LEX = Lexicon({}, {}, {"台上", "台抗"})


def test_民事裁判_states_the_domain_but_not_the_kind():
    j = extract_full(normalize("此有最高法院114年度台抗字第204號民事裁判可資參照。"), LEX).judgments[0]
    assert j.domain_stated == "民事" and j.doc_kind is None and j.raw.endswith("民事裁判")


def test_民事判決_unchanged():
    j = extract_full(normalize("最高法院114年度台上字第1號民事判決"), LEX).judgments[0]
    assert j.domain_stated == "民事" and j.doc_kind == "判決"
