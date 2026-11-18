"""issues-review (REVIEW_V5 problem 2). MockClient only; temp database."""
import json

import pytest
from typer.testing import CliRunner

from citecheck import issues_review as R
from citecheck.cli import app
from citecheck.db import connect
from citecheck.index import build_index
from citecheck.issues import ensure_issues
from citecheck.llm import MockClient

REASON = ["一、本件被上訴人主張：伊與上訴人訂約。上訴人未給付價金。",
          "二、上訴人則以：契約無效。不應給付價金。",
          "三、原審以契約有效，判命上訴人給付。因而為上訴人敗訴之判決。",
          "四、本院按契約是否有效，應依意思表示解釋。原審未詳查，自有可議。"]
TABLE = {"plaintiff": "APPELLEE", "issues": [{
    "title": "契約是否有效",
    "appellant": {"summary": "主張契約無效", "quotes": ["2.1"]},
    "appellee": None,
    "lower_court": {"summary": "認定契約有效", "quotes": ["3.1"]},
    "supreme_court": {"summary": "原審未詳查", "quotes": ["4.2"]},
    "supreme_vs_lower": "DISAGREE", "favors": "APPELLANT"}]}
YES = '{"faithful":true,"reason":"相符"}'
NO = '{"faithful":false,"reason":"原文沒有這樣說"}'
COVERED = '{"covered":true,"missing":[],"reason":"涵蓋"}'


@pytest.fixture()
def con(tmp_path):
    c = connect(tmp_path / "r.db")
    text = ("最高法院民事判決\n\n主文\n原判決廢棄，發回台灣高等法院。\n\n理由\n" + "\n".join(REASON) + "\n中華民國115年1月1日\n")
    c.execute("INSERT INTO judgments(jid, year, case_word, case_no, doc_kind, date, title, full_text, pdf_url, month, "
              "procedural_dismissal) VALUES(?,?,?,?,?,?,?,?,?,?,0)",
              ("TPSV,115,台上,1,20260101,1", 115, "台上", 1, "判決", "1150101", "", text, "http://pdf", "202601"))
    c.commit()
    build_index(c)
    gen = MockClient(json.dumps(TABLE, ensure_ascii=False))
    gen.model = "writer-model"
    assert ensure_issues(c, "TPSV,115,台上,1,20260101,1", gen) == "ok"
    yield c
    c.close()


def test_each_cell_gets_only_its_quoted_sentences(con):
    reviewer = MockClient([YES, YES, NO, COVERED])
    r = R.review_one(con, "TPSV,115,台上,1,20260101,1", reviewer)
    assert [c["faithful"] for c in r["cells"]] == [True, True, False] and r["coverage"]["covered"] is True
    first_user = reviewer.calls[0][1]
    assert "摘要：主張契約無效" in first_user and "二、上訴人則以：契約無效。" in first_user
    assert "不應給付價金" not in first_user                       # only the quoted sentence, not the paragraph
    assert "整理出的爭點：\n1. 契約是否有效" in reviewer.calls[-1][1]


def test_unparseable_answer_is_retried_then_unknown(con):
    reviewer = MockClient(["是", "還是不知道", YES, YES, COVERED])
    r = R.review_one(con, "TPSV,115,台上,1,20260101,1", reviewer)
    assert r["cells"][0]["faithful"] is None and r["cells"][1]["faithful"] is True


def test_summary_file_and_rates(con, tmp_path):
    reviewer = MockClient([YES, YES, NO, '{"covered":false,"missing":["價金"],"reason":"漏列"}'])
    reviewer.model = "reviewer-model"
    text = R.review_samples(con, reviewer, tmp_path / "out", n=5)
    assert "忠實率：2/3 = 0.667" in text and "涵蓋率：0/1 = 0.000" in text and "未通過門檻" in text
    assert "原文沒有這樣說" in text and "漏列：價金" in text and R.AI_LABEL in text
    lines = (tmp_path / "out" / "_review.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["table_model"] == "writer-model"


def test_same_model_is_flagged(con, tmp_path):
    reviewer = MockClient([YES, YES, YES, COVERED])
    reviewer.model = "writer-model"
    assert "自己檢查自己" in R.review_samples(con, reviewer, tmp_path / "out", n=5)


def test_cli_needs_a_review_model(monkeypatch):
    for k in ("CITECHECK_REVIEW_MODEL", "CITECHECK_REVIEW_PROVIDER", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    r = CliRunner().invoke(app, ["issues-review"])
    assert r.exit_code == 2 and "CITECHECK_REVIEW_MODEL" in r.output


def test_cli_refuses_self_review(monkeypatch):
    monkeypatch.setenv("CITECHECK_REVIEW_MODEL", "same")
    monkeypatch.setenv("CITECHECK_MODEL", "same")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-key")
    monkeypatch.delenv("CITECHECK_REVIEW_PROVIDER", raising=False)
    monkeypatch.delenv("CITECHECK_PROVIDER", raising=False)
    r = CliRunner().invoke(app, ["issues-review"])
    assert r.exit_code == 2 and "自己檢查自己" in r.output
