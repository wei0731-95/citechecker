"""SPEC_V4 Phase I: AI-organised issue table. MockClient only; temp database."""
import json

import pytest

from citecheck import issues as I
from citecheck.db import connect
from citecheck.index import build_index, segments_of
from citecheck.llm import MockClient
from citecheck.sides import Speaker

REASON = ["一、本件被上訴人主張：伊與上訴人訂約，上訴人未給付價金。",      # 1 被上訴人
          "二、上訴人則以：契約無效，不應給付。",                          # 2 上訴人
          "三、原審以契約有效，判命上訴人給付，因而為上訴人敗訴之判決。",    # 3 原審
          "四、本院按契約是否有效，應依意思表示解釋，原審未詳查，自有可議。"]  # 4 本院


def full_text(reason=REASON, main="原判決廢棄，發回台灣高等法院。"):
    return ("最高法院民事判決\n\n主文\n" + main + "\n\n理由\n" + "\n".join(reason) +
            "\n中華民國115年1月1日\n")


@pytest.fixture()
def con(tmp_path):
    c = connect(tmp_path / "i.db")
    yield c
    c.close()


def add(con, jid="TPSV,115,台上,1,20260101,1", text=None, kind="判決", no=1):
    con.execute("INSERT INTO judgments(jid, year, case_word, case_no, doc_kind, date, title, full_text, "
                "pdf_url, month, procedural_dismissal) VALUES(?,?,?,?,?,?,?,?,?,?,0)",
                (jid, 115, "台上", no, kind, "1150101", "", text or full_text(), "http://pdf", "202601"))
    con.commit()
    build_index(con)
    return jid


def good(**over):
    d = {"plaintiff": "APPELLEE", "issues": [{
        "title": "契約是否有效",
        "appellant": {"summary": "主張契約無效", "paras": [2]},
        "appellee": {"summary": "主張上訴人未給付價金", "paras": [1]},
        "lower_court": {"summary": "認定契約有效", "paras": [3]},
        "supreme_court": {"summary": "契約是否有效應依意思表示解釋", "paras": [4]},
        "supreme_vs_lower": "DISAGREE", "favors": "APPELLANT"}]}
    d.update(over)
    return d


def inp(con, jid):
    return I.build_input(segments_of(con, jid))


def raw(d):
    return json.dumps(d, ensure_ascii=False)


def with_issue(**kw):
    d = good()
    d["issues"][0].update(kw)
    return d


# ---------------------------------------------------------------- prompt and input
def test_prompt_is_verbatim():
    assert I.ISSUES_SYSTEM_PROMPT.startswith("你是法律文件整理助手。你會收到最高法院一件民事判決的主文")
    assert I.ISSUES_SYSTEM_PROMPT.endswith("只輸出 JSON，不要任何其他文字。")
    assert "最多 6 個" in I.ISSUES_SYSTEM_PROMPT and "不超過 60 字" in I.ISSUES_SYSTEM_PROMPT
    assert (I.ISSUES_PROMPT_VERSION, I.ISSUES_MAX_TOKENS, I.ISSUES_MAX_CHARS) == (2, 3000, 20_000)   # v2: 2026-11-18
    assert I.ISSUES_USER_SUFFIX.startswith("\n\n請輸出：\n{\"plaintiff\":\"APPELLEE\"")


def test_input_format_numbers_speakers_and_main(con):
    jid = add(con)
    i = inp(con, jid)
    assert i.user.startswith("主文：原判決廢棄，發回台灣高等法院。\n\n理由段落：\n[1][被上訴人] {1}一、本件被上訴人主張")
    assert "[2][上訴人] {1}二、上訴人則以" in i.user and "[3][原審] {1}三、" in i.user and "[4][本院] {1}四、" in i.user
    assert i.user.endswith(I.ISSUES_USER_SUFFIX) and not i.too_long
    assert i.speakers[2] == Speaker.APPELLANT
    assert i.idx[1] == [s.index for s in segments_of(con, jid) if s.text.startswith('一、')][0]   # number maps to segments.idx
    assert sorted(i.idx) == [1, 2, 3, 4]


# ---------------------------------------------------------------- I3, one failure each
def test_good_response_passes(con):
    r = I.parse_issues(raw(good()), inp(con, add(con)))
    assert r["issues"][0]["notes"] == [] and r["plaintiff"] == "APPELLEE"


@pytest.mark.parametrize("bad", [
    "not json",
    '{"plaintiff":"APPELLEE"}',                                         # missing field
    raw(good(plaintiff="BOTH")),                                        # enum
    raw(with_issue(favors="X")),                                        # enum
    raw(with_issue(supreme_vs_lower="MAYBE")),                          # enum
    raw(good(issues=[])),                                               # 0 issues
    raw(with_issue(title="")),                                          # title length
    raw(with_issue(title="甲" * 31)),
    raw(with_issue(appellant={"summary": "甲" * 61, "paras": [2]})),    # summary length
    raw(with_issue(appellant={"summary": "", "paras": [2]})),
    raw(with_issue(appellant={"summary": "主張", "paras": []})),        # no paragraph cited
    raw(with_issue(appellant={"summary": "主張", "paras": [99]})),      # paragraph does not exist
    raw(with_issue(appellant={"summary": "主張", "paras": [3]})),       # 原審 text in the 上訴人 cell
    raw(with_issue(appellee={"summary": "主張", "paras": [2]})),        # 上訴人 text in the 被上訴人 cell
    raw(with_issue(supreme_court={"summary": "見解", "paras": [3]})),   # 原審 text as 本院
    raw(with_issue(lower_court={"summary": "見解", "paras": [4]})),     # 本院 text as 原審
    raw(with_issue(appellant=None, appellee=None, lower_court=None)),   # fewer than two cells
    raw(with_issue(supreme_court=None, supreme_vs_lower="DISAGREE")),   # no 本院 cell but a verdict
])
def test_each_validation_failure(con, bad):
    with pytest.raises(ValueError):
        I.parse_issues(bad, inp(con, add(con)))


def test_seven_issues_rejected(con):
    d = good()
    d["issues"] = d["issues"] * 7
    with pytest.raises(ValueError):
        I.parse_issues(raw(d), inp(con, add(con)))


def test_notes(con):
    i = inp(con, add(con))
    r = I.parse_issues(raw(with_issue(lower_court=None)), i)
    assert I.NOTE_LOWER_EMPTY in r["issues"][0]["notes"]
    no_reversal = add(con, "TPSV,115,台上,2,20260101,1", full_text(main="上訴駁回。"), no=2)
    r = I.parse_issues(raw(good()), inp(con, no_reversal))
    assert I.NOTE_NO_REVERSAL in r["issues"][0]["notes"]


# ---------------------------------------------------------------- calls and storage
def test_retry_once_then_success(con):
    jid = add(con)
    c = MockClient(["garbage", raw(good())])
    assert I.ensure_issues(con, jid, c) == "ok" and c.api_calls == 2
    stored = I.load_issues(con, jid)
    assert stored["status"] == "ok" and stored["prompt_version"] == 2
    para_idx = stored["result"]["issues"][0]["appellant"]["paras"]
    assert para_idx == [s.index for s in segments_of(con, jid) if s.text.startswith("二、")]  # numbers -> segments.idx


def test_two_failures_are_recorded_as_failed(con):
    jid = add(con)
    c = MockClient("garbage")
    assert I.ensure_issues(con, jid, c) == "failed" and c.api_calls == 2
    row = I.load_issues(con, jid)
    assert row["status"] == "failed" and row["result"] is None


def test_too_long_does_not_call(con):
    jid = add(con, text=full_text(reason=["一、本件被上訴人主張：" + "甲" * 20_001 + "。"]))
    c = MockClient(raw(good()))
    assert I.ensure_issues(con, jid, c) == "too_long" and c.api_calls == 0
    assert I.load_issues(con, jid)["status"] == "too_long"


def test_same_model_reuses_other_model_redoes(con, monkeypatch):
    jid = add(con)
    a = MockClient(raw(good()))
    a.model = "m1"
    monkeypatch.delenv("CITECHECK_MODEL", raising=False)
    assert I.ensure_issues(con, jid, a) == "ok" and a.api_calls == 1
    assert I.ensure_issues(con, jid, a) == "ok" and a.api_calls == 1      # reused
    b = MockClient(raw(good()))
    b.model = "m2"
    assert I.ensure_issues(con, jid, b) == "ok" and b.api_calls == 1      # another model -> redone
    assert I.load_issues(con, jid)["model"] == "m2"


def test_failed_is_retried_next_time(con):
    jid = add(con)
    assert I.ensure_issues(con, jid, MockClient("garbage")) == "failed"
    ok = MockClient(raw(good()))
    assert I.ensure_issues(con, jid, ok) == "ok" and ok.api_calls == 1


def test_ruling_is_not_processed(con):
    jid = add(con, kind="裁定")
    c = MockClient(raw(good()))
    assert I.ensure_issues(con, jid, c) is None and c.api_calls == 0


def test_build_index_clears_the_table(con):
    jid = add(con)
    I.ensure_issues(con, jid, MockClient(raw(good())))
    build_index(con, rebuild=True)
    assert I.load_issues(con, jid) is None


# ---------------------------------------------------------------- I4
def test_plaintiff_label_agree_disagree_unknown():
    assert I.plaintiff_agreed("APPELLEE", Speaker.APPELLEE) == "APPELLEE"
    assert I.plaintiff_agreed("APPELLANT", Speaker.APPELLEE) is None
    assert I.plaintiff_agreed("UNKNOWN", Speaker.APPELLEE) is None
    assert I.plaintiff_agreed("APPELLEE", None) is None


def test_stored_plaintiff_uses_rule_agreement(con):
    jid = add(con)
    I.ensure_issues(con, jid, MockClient(raw(good())))            # rule: 被上訴人主張 / 上訴人則以 -> APPELLEE
    assert I.load_issues(con, jid)["result"]["plaintiff"] == "APPELLEE"
    jid2 = add(con, "TPSV,115,台上,2,20260101,1", no=2)
    I.ensure_issues(con, jid2, MockClient(raw(good(plaintiff="APPELLANT"))))
    r = I.load_issues(con, jid2)["result"]
    assert r["plaintiff"] is None and r["plaintiff_ai"] == "APPELLANT" and r["plaintiff_rule"] == "APPELLEE"


# ---------------------------------------------------------------- samples
def test_write_samples(con, tmp_path):
    add(con)
    I.write_samples(con, MockClient(raw(good())), tmp_path / "out", n=5, seed=1)
    assert (tmp_path / "out" / "_summary.md").read_text(encoding="utf-8").count("ok 1") == 1
    assert list((tmp_path / "out").glob("TPSV_*.md"))


# ---------------------------------------------------------------- SPEC_V5 Phase J
def two_issues(second):
    d = good()
    d["issues"].append({**good()["issues"][0], **second})
    return d


def test_j1_only_the_bad_issue_is_dropped(con):
    jid = add(con)
    bad = {"title": "第二個", "appellant": {"summary": "主張", "paras": [3]}}      # 原審 paragraph in the 上訴人 cell
    c = MockClient(raw(two_issues(bad)))
    assert I.ensure_issues(con, jid, c) == "ok" and c.api_calls == 1
    r = I.load_issues(con, jid)["result"]
    assert len(r["issues"]) == 1 and r["dropped_count"] == 1
    assert I.parse_issues(raw(two_issues(bad)), inp(con, jid))["dropped"][0]["n"] == 2


def test_j1_all_issues_bad_rejects_and_retries(con):
    jid = add(con)
    bad = good()
    bad["issues"][0]["appellant"] = {"summary": "主張", "paras": [3]}
    c = MockClient(raw(bad))
    assert I.ensure_issues(con, jid, c) == "failed" and c.api_calls == 2


def test_j2_favors_without_a_supreme_cell_drops_the_issue(con):
    d = two_issues({"title": "第二個", "supreme_court": None, "supreme_vs_lower": "NOT_ADDRESSED",
                    "favors": "APPELLANT"})
    r = I.parse_issues(raw(d), inp(con, add(con)))
    assert len(r["issues"]) == 1 and "favors" in r["dropped"][0]["reason"]
    ok = two_issues({"title": "第二個", "supreme_court": None, "supreme_vs_lower": "NOT_ADDRESSED", "favors": "NONE"})
    assert len(I.parse_issues(raw(ok), inp(con, "TPSV,115,台上,1,20260101,1"))["issues"]) == 2


def test_j3_summary_reports_dropped_issues(con, tmp_path):
    add(con)
    bad = {"title": "第二個", "appellant": {"summary": "主張", "paras": [3]}}
    I.write_samples(con, MockClient(raw(two_issues(bad))), tmp_path / "o", n=3, seed=1)
    assert "被丟掉的爭點：1 個（1 份）" in (tmp_path / "o" / "_summary.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------- prompt v2: sentence-level quotes (2026-11-18)
QUOTED = ["一、本件被上訴人主張：伊與上訴人訂約。上訴人未給付價金。",            # 1 被上訴人: 2 sentences
          "二、上訴人則以：契約無效。不應給付價金。",                            # 2 上訴人
          "三、原審以契約有效，判命上訴人給付。因而為上訴人敗訴之判決。",        # 3 原審
          "四、本院按契約是否有效，應依意思表示解釋。原審未詳查，自有可議。"]    # 4 本院


def quoted(**over):
    d = {"plaintiff": "APPELLEE", "issues": [{
        "title": "契約是否有效",
        "appellant": {"summary": "主張契約無效", "quotes": ["2.1"]},
        "appellee": {"summary": "主張上訴人未給付價金", "quotes": ["1.2"]},
        "lower_court": {"summary": "認定契約有效", "quotes": ["3.1"]},
        "supreme_court": {"summary": "原審未詳查", "quotes": ["4.2", "4.1"]},
        "supreme_vs_lower": "DISAGREE", "favors": "APPELLANT"}]}
    d["issues"][0].update(over)
    return d


def test_sentences_split_and_short_pieces_join():
    assert I.sentences("甲乙丙丁戊己。庚辛壬癸子丑；寅卯辰巳午未。") == ["甲乙丙丁戊己。", "庚辛壬癸子丑；", "寅卯辰巳午未。"]
    assert I.sentences("甲乙丙丁戊己。（略）。") == ["甲乙丙丁戊己。（略）。"]
    assert I.sentences("沒有句號") == ["沒有句號"]


def test_input_numbers_every_sentence(con):
    i = inp(con, add(con, text=full_text(QUOTED)))
    assert "[4][本院] {1}四、本院按契約是否有效，應依意思表示解釋。{2}原審未詳查，自有可議。" in i.user
    assert i.sentence_count == {1: 2, 2: 2, 3: 2, 4: 2}


def test_quotes_pass_and_give_paragraphs(con):
    r = I.parse_issues(raw(quoted()), inp(con, add(con, text=full_text(QUOTED))))
    sup = r["issues"][0]["supreme_court"]
    assert sup["quotes"] == [[4, 2], [4, 1]] and sup["paras"] == [4]


@pytest.mark.parametrize("cell", [
    {"appellant": {"summary": "主張", "quotes": ["2.3"]}},            # sentence does not exist
    {"appellant": {"summary": "主張", "quotes": ["3.1"]}},            # 原審 sentence in the 上訴人 cell
    {"appellant": {"summary": "主張", "quotes": ["第2段"]}},          # not written as 段.句
    {"supreme_court": {"summary": "見解", "quotes": ["9.1"]}},        # paragraph does not exist
])
def test_bad_quotes_drop_the_issue(con, cell):
    with pytest.raises(ValueError):
        I.parse_issues(raw(quoted(**cell)), inp(con, add(con, text=full_text(QUOTED))))


def test_at_most_three_quotes_are_kept(con):
    d = quoted(appellee={"summary": "主張", "quotes": ["1.1", "1.2", "1.1", "1.2", " 1 . 1 "]},
               supreme_court={"summary": "見解", "quotes": ["4.1", "4.2"]})
    d["issues"][0]["appellant"] = {"summary": "主張", "quotes": ["2.1", "2.2"]}
    r = I.parse_issues(raw(d), inp(con, add(con, text=full_text(QUOTED))))
    assert r["issues"][0]["appellee"]["quotes"] == [[1, 1], [1, 2]]


def test_stored_quotes_point_at_segments(con):
    jid = add(con, text=full_text(QUOTED))
    assert I.ensure_issues(con, jid, MockClient(raw(quoted()))) == "ok"
    cell = I.load_issues(con, jid)["result"]["issues"][0]["supreme_court"]
    seg = [s for s in segments_of(con, jid) if s.text.startswith("四、")][0]
    assert cell["quotes"] == [[seg.index, 2], [seg.index, 1]] and cell["paras"] == [seg.index]
    text = I.format_text(jid, I.load_issues(con, jid)["result"], segments_of(con, jid))
    assert "「原審未詳查，自有可議。」" in text and "本院採哪一方說法：上訴人" in text


def test_prompt_v2_defines_favors_as_whose_argument():
    assert "採取哪一方的說法" in I.ISSUES_SYSTEM_PROMPT and "不是指最後誰勝訴" in I.ISSUES_SYSTEM_PROMPT
    assert "發回再查" not in I.ISSUES_SYSTEM_PROMPT
    assert '"quotes":["6.3"]' in I.ISSUES_USER_SUFFIX
