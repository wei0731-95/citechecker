"""Rule checks from the judgment_lab experiment (2026-11-18): outcome of the 主文 and the court's evaluative phrases."""
import pytest

from citecheck.court_rules import OUTCOME_TEXT, court_stance, is_closing, outcome


@pytest.mark.parametrize("main, kind", [
    ("原判決廢棄，發回臺灣高等法院。", "REMAND"),
    ("原判決除假執行部分外廢棄，發回臺灣高等法院臺中分院。", "REMAND"),
    ("原判決關於命上訴人給付部分廢棄，發回臺灣高等法院。其他上訴駁回。", "PARTIAL_REMAND"),
    ("原判決關於命上訴人移轉登記部分廢棄。上開廢棄部分，被上訴人在第二審之上訴駁回。", "PARTIAL_REVERSE"),
    ("原判決廢棄。被上訴人沈某擔任董事之職務，應予解任。", "REVERSE"),
    ("上訴駁回。第三審訴訟費用由上訴人負擔。", "DISMISS"),
    ("再審之訴駁回。再審訴訟費用由再審原告負擔。", "RETRIAL_DISMISS"),
    ("再審原告再審之訴均駁回。", "RETRIAL_DISMISS"),
    ("", None),
])
def test_outcome_from_main_text(main, kind):
    assert outcome(main) == kind
    assert kind is None or kind in OUTCOME_TEXT


@pytest.mark.parametrize("sentence, stance", [
    ("原審未詳查，遽為不利上訴人之判斷，自有可議。", ("DISAGREE", "可議")),
    ("原審據以為上訴人敗訴之判決，尚嫌速斷。", ("DISAGREE", "速斷")),
    ("原審因而為上訴人不利之判決，經核於法並無違誤。", ("AGREE", "經核於法")),        # not the DISAGREE word 違誤
    ("原審本此見解，為上訴人敗訴之判決，核無違誤。", ("AGREE", "核無違誤")),
    ("理由雖有不同，結論並無二致，仍應維持。", ("AGREE", "仍應維持")),
    ("上訴論旨，指摘原判決違背法令，求予廢棄，非無理由。", ("DISAGREE", "非無理由")),
    ("上訴論旨，指摘原判決違背法令，求予廢棄，非有理由。", ("AGREE", "非有理由")),
    ("按當事人主張有利於己之事實者，就其事實有舉證之責任。", None),
])
def test_court_stance(sentence, stance):
    assert court_stance(sentence) == stance


def test_closing_lines():
    assert is_closing("上訴論旨，指摘原判決不當，非有理由。") and is_closing("據上論結，本件上訴為無理由。")
    assert not is_closing("原審未詳查，自有可議。")
