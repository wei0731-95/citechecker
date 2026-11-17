from citecheck.models import SegmentRole as R
from citecheck.segment import Segment, segment
from citecheck.sides import (Speaker, numbered_reason, plaintiff_by_rule, speaker_of, speakers_of)

S = Speaker


def _party(text, marker="(當事人陳述句)"):
    return Segment(0, R.PARTY_CLAIM, text, "reason", marker)


def test_subject_decides_the_side():
    assert speaker_of(_party("一、本件被上訴人主張：伊與上訴人訂約。", "本件被上訴人主張")) == S.APPELLEE
    assert speaker_of(_party("二、上訴人則以：契約無效。", "上訴人則以")) == S.APPELLANT
    assert speaker_of(_party("上訴意旨略以：原判決違背法令。", "上訴意旨")) == S.APPELLANT
    assert speaker_of(_party("上訴論旨，指摘原判決不當。", "上訴論旨")) == S.APPELLANT
    assert speaker_of(_party("甲公司主張：應給付貨款。")) == S.PARTY_UNKNOWN
    assert speaker_of(_party("抗告意旨略以：原裁定不當。", "抗告意旨")) == S.PARTY_UNKNOWN


def test_beishangsuren_is_checked_before_shangsuren():
    assert speaker_of(_party("被上訴人辯稱：伊已清償。", "被上訴人則以")) == S.APPELLEE


def test_other_roles_map_directly():
    assert speaker_of(Segment(0, R.LOWER_COURT, "原審以…", "reason", "原審")) == S.LOWER_COURT
    assert speaker_of(Segment(0, R.SUPREME_COURT, "本院按…", "reason", "本院")) == S.SUPREME_COURT
    assert speaker_of(Segment(0, R.MAIN_TEXT, "上訴駁回。", "main", None)) == S.MAIN_TEXT
    assert speaker_of(Segment(0, R.UNKNOWN, "最高法院民事判決", "header", None)) == S.OTHER
    assert speaker_of(Segment(0, R.UNKNOWN, "中華民國115年1月1日", "footer", None)) == S.OTHER


def test_unmarked_paragraph_keeps_previous_party_speaker():
    segs = [_party("一、本件被上訴人主張：甲。", "本件被上訴人主張"),
            Segment(1, R.PARTY_CLAIM, "又稱乙。", "reason", None),
            _party("二、上訴人則以：丙。", "上訴人則以"),
            Segment(3, R.PARTY_CLAIM, "並稱丁。", "reason", None)]
    assert speakers_of(segs) == [S.APPELLEE, S.APPELLEE, S.APPELLANT, S.APPELLANT]


def _judgment(reason: list[str]) -> list[Segment]:
    return segment("最高法院民事判決\n\n主文\n原判決廢棄。\n\n理由\n" + "\n".join(reason) +
                   "\n中華民國115年1月1日\n")


def test_full_text_labels():
    segs = _judgment(["一、本件被上訴人主張：伊與上訴人訂約。", "二、上訴人則以：契約無效。",
                      "三、原審以…認定上訴人應給付。", "四、本院按契約應依意思表示解釋。"])
    got = [sp for _, sp, _ in numbered_reason(segs)]
    assert got == [S.APPELLEE, S.APPELLANT, S.LOWER_COURT, S.SUPREME_COURT]
    assert [n for n, _, _ in numbered_reason(segs)] == [1, 2, 3, 4]      # 理由內從 1 起算


def test_plaintiff_by_rule_holds():
    segs = _judgment(["一、本件被上訴人主張：伊與上訴人訂約。", "二、上訴人則以：契約無效。"])
    assert plaintiff_by_rule(segs) == S.APPELLEE


def test_plaintiff_by_rule_not_decided():
    # first party paragraph is not a 主張
    assert plaintiff_by_rule(_judgment(["一、上訴意旨略以：原判決不當。", "二、本院按…。"])) is None
    # the other side never answers with 則以／辯稱／抗辯
    assert plaintiff_by_rule(_judgment(["一、上訴人主張：甲。", "二、被上訴人主張：乙。"])) is None
    # first speaker cannot be told
    assert plaintiff_by_rule(_judgment(["一、甲公司主張：甲。", "二、上訴人則以：乙。"])) is None
    assert plaintiff_by_rule(_judgment(["一、本院按…。"])) is None


def test_ruling_is_unaffected():
    segs = segment("最高法院民事裁定\n\n主文\n抗告駁回。\n\n理由\n按抗告應具備要件。\n中華民國115年1月1日\n")
    sps = [sp for _, sp, _ in numbered_reason(segs)]
    assert sps and all(sp == S.SUPREME_COURT for sp in sps)
    assert plaintiff_by_rule(segs) is None
