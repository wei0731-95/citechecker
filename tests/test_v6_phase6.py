"""SPEC_V6 Phase 6: Word upload, Word export with comments, masking before the AI, failure log."""
import io
import json
import urllib.error
import urllib.request

import docx
import pytest

from citecheck import llm
from citecheck.db import connect, set_meta
from citecheck.export_docx import build_docx, docx_text
from citecheck.extract import Lexicon
from citecheck.llm import MockClient, log_failure
from citecheck.redact import redact
from citecheck.report import LEVEL_LABEL, build_report, render_html
from citecheck.server import MAX_FILE, MSG_BAD_FILE

from test_server import ROOT, _snapshot, base, srv  # noqa: F401  (fixture)

LEX = Lexicon({"民法": "民法"}, {}, {"台上"})


@pytest.fixture()
def con(tmp_path):
    c = connect(tmp_path / "t.db")
    c.execute("INSERT INTO laws(law_name, modified_date) VALUES('民法','2025')")
    c.execute("INSERT INTO articles VALUES('民法','184','因故意或過失，不法侵害他人之權利者，負損害賠償責任。')")
    set_meta(c, "months_imported", json.dumps(["202601", "202602"]))
    c.commit()
    return c


# ------------------------------------------------------------------ 6.3 masking
@pytest.mark.parametrize("text,label", [
    ("原告身分證字號A123456789", "［身分證］"), ("被告 F223456789 到庭", "［身分證］"),
    ("統一編號：12345678", "［統一編號］"), ("統編為87654321之公司", "［統一編號］"),
    ("電話0912-345-678", "［電話］"), ("手機0912345678", "［電話］"),
    ("市話(02)2345-6789", "［電話］"), ("市話07-123-4567", "［電話］"),
    ("寄至a.b@example.com.tw", "［電子郵件］"), ("信箱 lawyer_1@firm.tw", "［電子郵件］"),
    ("住臺北市大安區復興南路一段390號3樓", "［地址］"), ("設新北市板橋區文化路二段10巷5號之1", "［地址］"),
])
def test_each_kind_is_masked(text, label):
    masked, n = redact(text)
    assert label in masked and n == 1


@pytest.mark.parametrize("text", [
    "依民法第184條第1項前段規定", "最高法院115年度台上字第114號判決意旨參照",
    "請求新台幣1,234,567元及自112年1月1日起至清償日止按年息5%計算之利息",
    "民國97年5月23日修正前民法第1030條之1第1項", "臺北地方法院112年度訴字第1234號",
])
def test_legal_text_is_never_masked(text):
    assert redact(text) == (text, 0)


def test_only_the_text_sent_out_is_masked(con):
    brief = "被告A123456789未依民法第184條規定賠償，電話0912-345-678。"
    m = MockClient(json.dumps({"relation": "NO_DESCRIPTION", "confidence": 0.9}))
    r = build_report(brief, "x", con, LEX, m)
    sent = "".join(u for _, u in m.calls)
    assert m.calls and "A123456789" not in sent and "0912-345-678" not in sent and "［身分證］" in sent
    assert "A123456789" in r.statutes[0].claim_sentence                  # the report keeps the original
    assert r.stats.redacted == 2
    assert "已先自動遮蔽 2 處個人資料" in render_html(r)


def test_no_mask_note_without_ai(con):
    assert "自動遮蔽" not in render_html(build_report("依民法第184條規定。", "x", con, LEX))


# ------------------------------------------------------------------ 6.4 failure log
def test_failure_log_keeps_no_output_by_default(tmp_path, monkeypatch):
    path = tmp_path / "f.log"
    monkeypatch.setenv("CITECHECK_FAILURE_LOG", str(path))
    log_failure("Expecting value: line 1 column 1 (char 0) 書狀內容", "書狀內容被模型重複了")
    entry = json.loads(path.read_text(encoding="utf-8"))
    assert entry == {"error": "Expecting value", "raw_chars": 10}


def test_failure_log_debug_switch_and_serve_mode(tmp_path, monkeypatch):
    path = tmp_path / "f.log"
    monkeypatch.setenv("CITECHECK_FAILURE_LOG", str(path))
    monkeypatch.setenv("CITECHECK_DEBUG_LOG", "1")
    log_failure("bad", "模型輸出")
    assert json.loads(path.read_text(encoding="utf-8").splitlines()[0])["raw"] == "模型輸出"
    monkeypatch.setattr(llm, "SERVE_MODE", True)
    log_failure("bad", "模型輸出二")
    assert "raw" not in json.loads(path.read_text(encoding="utf-8").splitlines()[1])


# ------------------------------------------------------------------ 6.2 Word export
def comments_of(data: bytes) -> list[str]:
    d = docx.Document(io.BytesIO(data))
    return [c.text for c in d.comments]


def make_docx(paragraphs) -> bytes:
    d = docx.Document()
    for runs in paragraphs:
        p = d.add_paragraph()
        for text, bold in runs:
            p.add_run(text).bold = bold
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_pasted_text_export_has_one_comment_per_citation(con):
    r = build_report("依民法第184條及民法第9999條規定。\n最高法院115年度台上字第7號民事判決參照。", "x", con, LEX)
    cs = comments_of(build_docx(r))
    assert len(cs) == len(r.statutes) + len(r.judgments) + len(r.other_authorities) == 3
    assert any(LEVEL_LABEL["check"] in c for c in cs) and all(c.startswith("【") for c in cs)


def test_no_citation_no_comment(con):
    assert comments_of(build_docx(build_report("本件事實如下。", "x", con, LEX))) == []


def test_uploaded_docx_keeps_its_formatting(con):
    src = make_docx([[("原告", True), ("依民法第184條", False), ("請求賠償。", True)], [("第二段文字。", False)]])
    r = build_report(docx_text(src), "x", con, LEX)
    out = docx.Document(io.BytesIO(build_docx(r, src)))
    assert [p.text for p in out.paragraphs] == ["原告依民法第184條請求賠償。", "第二段文字。"]
    runs = [(run.text, run.bold) for run in out.paragraphs[0].runs if run.text]
    # the non-bold run was split at the citation; every piece keeps its formatting
    assert runs == [("原告", True), ("依", False), ("民法第184條", False), ("請求賠償。", True)]
    assert len(out.comments) == 1


# ------------------------------------------------------------------ 6.1 upload (web page)
def post_file(srv, filename, data, text="", ctype="application/octet-stream"):
    boundary = "----citecheckTEST"
    parts = [
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"text\"\r\n\r\n{text}\r\n".encode("utf-8"),
        (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
         f"Content-Type: {ctype}\r\n\r\n").encode("utf-8") + data + b"\r\n",
        f"--{boundary}--\r\n".encode("utf-8"),
    ]
    body = b"".join(parts)
    req = urllib.request.Request(base(srv) + "/check", data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, ""


def test_upload_docx_gives_a_report_with_word_download(srv):  # noqa: F811
    status, html = post_file(srv, "書狀.docx", make_docx([[("依民法第184條請求。", False)]]))
    assert status == 200 and "引用查核報告" in html and "（上傳的 Word 檔）" in html
    link = html.split('href="/export?t=')[1].split('"')[0]
    with urllib.request.urlopen(base(srv) + "/export?t=" + link) as resp:
        data = resp.read()
        assert resp.headers["Content-Type"].startswith("application/vnd.openxmlformats")
    assert len(comments_of(data)) == 1


def test_renamed_exe_is_refused(srv):  # noqa: F811
    status, html = post_file(srv, "brief.docx", b"MZ\x90\x00" + b"\x00" * 100)
    assert status == 200 and MSG_BAD_FILE in html
    status, html = post_file(srv, "brief.exe", make_docx([[("依民法第184條。", False)]]))
    assert MSG_BAD_FILE in html


def test_too_large_upload_is_413(srv):  # noqa: F811
    assert post_file(srv, "big.docx", b"PK" + b"0" * (MAX_FILE + 10))[0] == 413


def test_unknown_export_token_is_404(srv):  # noqa: F811
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(base(srv) + "/export?t=nope")
    assert e.value.code == 404


def test_pasted_text_still_works_through_the_multipart_form(srv):  # noqa: F811
    boundary = "----x"
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"text\"\r\n\r\n依民法第184條請求。\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"\"\r\n"
            f"Content-Type: application/octet-stream\r\n\r\n\r\n--{boundary}--\r\n").encode("utf-8")
    req = urllib.request.Request(base(srv) + "/check", data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req) as resp:
        html = resp.read().decode("utf-8")
    assert "（網頁貼上）" in html and "民法第184條" in html


def test_uploaded_content_never_reaches_the_disk(srv, tmp_path, capfd):  # noqa: F811
    marker = "上傳獨特標記QWE987"
    before = {f: _snapshot(f) for f in (ROOT / "data", tmp_path)}
    post_file(srv, "x.docx", make_docx([[(f"{marker}。依民法第184條規定。", False)]]))
    for folder, snap in before.items():
        for p, st in _snapshot(folder).items():
            if snap.get(p) != st:
                assert marker.encode("utf-8") not in p.read_bytes(), p
    assert marker not in capfd.readouterr().err
