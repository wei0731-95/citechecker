"""SPEC_V4 Phase W: the judgment page. Local server on a random port; fake database and MockClient only."""
import http.client
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from citecheck import server as srv_mod
from citecheck.db import connect, set_meta
from citecheck.index import build_index
from citecheck.issues import ensure_issues
from citecheck.judgment_view import (AI_NOTE, BUTTON_TEXT, EMPTY_CELL, NOT_FOUND_MESSAGE, RULING_MESSAGE,
                                     STATUS_MESSAGE, TAG_CONTESTED, TAG_DISAGREE)
from citecheck.llm import MockClient
from citecheck.report import HEADER_STATEMENT
from citecheck.server import ENV_HELP, make_server

ROOT = Path(__file__).parent.parent
JID = "TPSV,115,台上,1,20260101,1"
REASON = ["一、本件被上訴人主張：伊與上訴人訂約，上訴人未給付價金。",
          "二、上訴人則以：契約無效，不應給付。",
          "三、原審以契約有效，判命上訴人給付，因而為上訴人敗訴之判決。",
          "四、本院按契約是否有效，應依意思表示解釋，原審未詳查，自有可議。"]


def full_text(reason=REASON, kind="判決"):
    return f"最高法院民事{kind}\n\n主文\n原判決廢棄，發回台灣高等法院。\n\n理由\n" + "\n".join(reason) + "\n中華民國115年1月1日\n"


def ai(summary="契約是否有效應依意思表示解釋"):
    return json.dumps({"plaintiff": "APPELLEE", "issues": [{
        "title": "契約是否有效",
        "appellant": {"summary": "主張契約無效", "paras": [2]},
        "appellee": {"summary": "主張上訴人未給付價金", "paras": [1]},
        "lower_court": {"summary": "認定契約有效", "paras": [3]},
        "supreme_court": {"summary": summary, "paras": [4]},
        "supreme_vs_lower": "DISAGREE", "favors": "APPELLANT"}]}, ensure_ascii=False)


def add(con, jid, no, kind="判決", text=None):
    con.execute("INSERT INTO judgments(jid, year, case_word, case_no, doc_kind, date, title, full_text, pdf_url, "
                "month, procedural_dismissal) VALUES(?,?,?,?,?,?,?,?,?,?,0)",
                (jid, 115, "台上", no, kind, "20260101", "", text or full_text(kind=kind), "http://pdf/x", "202601"))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db = tmp_path / "j.db"
    con = connect(db)
    add(con, JID, 1)                                                            # a 判決
    add(con, "TPSV,115,台上,2,20260101,1", 2, "裁定", full_text(kind="裁定"))    # a 裁定
    add(con, "TPSV,115,台上,3,20260101,1", 3)                                    # 判決 and 裁定 share 115 台上 3
    add(con, "TPSV,115,台上,3,20260102,2", 3, "裁定", full_text(kind="裁定"))
    set_meta(con, "months_imported", json.dumps(["202601", "202602"]))
    con.commit()
    build_index(con)
    con.close()
    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(srv_mod, "CachingClient", lambda inner, model: inner)   # no cache files in the repo
    monkeypatch.delenv("CITECHECK_MODEL", raising=False)
    server = make_server("127.0.0.1", 0, db)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server, db
    server.shutdown()
    server.server_close()


def base(s):
    return f"http://127.0.0.1:{s.server_address[1]}"


def get(s, q):
    with urllib.request.urlopen(base(s) + "/judgment?q=" + urllib.parse.quote(q)) as r:
        return r.status, r.read().decode("utf-8")


def post_issues(s, jid, headers=None):
    req = urllib.request.Request(base(s) + "/judgment/issues", data=urllib.parse.urlencode({"jid": jid}).encode(),
                                 headers=headers or {})
    with urllib.request.urlopen(req) as r:
        return r.status, r.read().decode("utf-8")


def store(db, client, jid=JID):
    con = connect(db)
    status = ensure_issues(con, jid, client)
    con.close()
    return status


@pytest.fixture(autouse=True)
def _no_real_api(monkeypatch):
    def boom():
        raise AssertionError("GET must not reach the AI client")
    monkeypatch.setattr(srv_mod, "client_from_env", boom)


# ---------------------------------------------------------------- lookup
def test_lookup_by_case_number_and_by_jid(env):
    s, _ = env
    for q in ("115年度台上字第1號", JID):
        status, html = get(s, q)
        assert status == 200 and "原判決廢棄，發回台灣高等法院。" in html and HEADER_STATEMENT in html
        assert AI_NOTE in html and "http://pdf/x" in html


def test_several_matches_are_listed(env):
    s, _ = env
    _, html = get(s, "115年度台上字第3號")
    assert "對應到多件" in html and html.count("/judgment?q=") == 2 and "判決" in html and "裁定" in html


def test_not_found_shows_form_and_message(env):
    s, _ = env
    _, html = get(s, "115年度台上字第999號")
    assert NOT_FOUND_MESSAGE in html and 'action="/check"' in html


def test_ruling_shows_only_segments(env):
    s, _ = env
    _, html = get(s, "115年度台上字第2號")
    assert RULING_MESSAGE in html and BUTTON_TEXT not in html and "全文依角色分段" in html


# ---------------------------------------------------------------- page structure
def test_without_result_shows_button_and_segments(env):
    s, _ = env
    _, html = get(s, JID)
    assert BUTTON_TEXT in html and 'action="/judgment/issues"' in html
    assert html.count("<script>") == 1 and "src=" not in html and "http://" not in html.replace("http://pdf/x", "")
    for label in ("上訴人", "被上訴人", "原審", "本院"):
        assert f">[{ {'上訴人': 2, '被上訴人': 1, '原審': 3, '本院': 4}[label] }] {label}<" in html
    assert 'id="p' in html


def test_table_tags_details_and_plaintiff_label(env):
    s, db = env
    assert store(db, MockClient(ai())) == "ok"
    _, html = get(s, JID)
    for col in ("上訴人主張（第一審被告）", "被上訴人主張（第一審原告）", "原審見解", "最高法院見解", "結果"):
        assert col in html
    assert TAG_CONTESTED in html and TAG_DISAGREE in html
    assert "<details><summary>看原文</summary>" in html and "本院：不採原審" in html and "本院採哪一方說法：上訴人" in html   # prompt v2 label
    assert BUTTON_TEXT not in html and "契約是否有效應依意思表示解釋" in html


def test_empty_cell_text(env):
    s, db = env
    d = json.loads(ai())
    d["issues"][0]["appellee"] = None
    store(db, MockClient(json.dumps(d, ensure_ascii=False)))
    _, html = get(s, JID)
    assert EMPTY_CELL in html and TAG_CONTESTED not in html


def test_failed_and_too_long_messages(env):
    s, db = env
    assert store(db, MockClient("garbage")) == "failed"
    assert STATUS_MESSAGE["failed"] in get(s, JID)[1]
    big = "TPSV,115,台上,9,20260101,1"
    con = connect(db)
    add(con, big, 9, text=full_text(["一、本件被上訴人主張：" + "甲" * 20_001 + "。"]))
    con.commit()
    build_index(con)
    con.close()
    assert store(db, MockClient(ai()), big) == "too_long"
    assert STATUS_MESSAGE["too_long"] in get(s, big)[1]


def test_ai_text_is_escaped(env):
    s, db = env
    store(db, MockClient(ai("<script>alert(1)</script>見解")))
    _, html = get(s, JID)
    assert "<script>alert(1)" not in html and "&lt;script&gt;alert(1)" in html


# ---------------------------------------------------------------- POST /judgment/issues
def test_post_without_env_shows_variables(env, monkeypatch):
    s, _ = env
    import citecheck.llm as llm

    def raise_cfg():
        raise llm.LLMConfigError("未設定環境變數：CITECHECK_MODEL")
    monkeypatch.setattr(srv_mod, "client_from_env", raise_cfg)
    status, html = post_issues(s, JID)
    assert status == 200 and ENV_HELP in html and BUTTON_TEXT in html


def test_post_creates_and_reuses_result(env, monkeypatch):
    s, db = env
    mc = MockClient(ai())
    mc.model = "m"
    monkeypatch.setattr(srv_mod, "client_from_env", lambda: mc)
    _, html = post_issues(s, JID)
    assert "看原文" in html and mc.api_calls == 1
    post_issues(s, JID)
    assert mc.api_calls == 1                                                     # reused, no second call


def test_post_rejects_foreign_origin(env, monkeypatch):
    s, _ = env
    port = s.server_address[1]
    c = http.client.HTTPConnection("127.0.0.1", port)
    body = urllib.parse.urlencode({"jid": JID}).encode()
    c.request("POST", "/judgment/issues", body, {"Host": f"127.0.0.1:{port}", "Origin": "http://evil.example",
                                                  "Content-Length": str(len(body))})
    assert c.getresponse().status == 403


def test_other_paths_still_404(env):
    s, _ = env
    for path in ("/judgment/x", "/judgments", "/static/a"):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base(s) + path)
        assert e.value.code == 404


# ---------------------------------------------------------------- W3: link from the web report
def test_report_link_only_in_web_version(env, tmp_path):
    s, db = env
    brief = "按契約有效，最高法院115年度台上字第1號判決參照。"
    req = urllib.request.Request(base(s) + "/check", data=urllib.parse.urlencode({"text": brief}).encode())
    with urllib.request.urlopen(req) as r:
        html = r.read().decode("utf-8")
    assert "看這件裁判的各方主張整理" in html and 'target="_blank"' in html and "/judgment?q=" in html
    # a 裁定 gets no link
    req = urllib.request.Request(base(s) + "/check", data=urllib.parse.urlencode(
        {"text": "最高法院115年度台上字第2號裁定參照。"}).encode())
    with urllib.request.urlopen(req) as r:
        assert "看這件裁判的各方主張整理" not in r.read().decode("utf-8")
    # the static report (check command) has none
    from citecheck.extract import build_lexicon
    from citecheck.report import build_report, render_html
    con = connect(db)
    lex = build_lexicon(con, ROOT / "data/law_aliases.json", ROOT / "data/case_words_tps_civil.json")
    rep = build_report(brief, "x", con, lex, None)
    con.close()
    assert "看這件裁判的各方主張整理" not in render_html(rep)


# ---------------------------------------------------------------- SPEC_V5 J3
def _dropped(db, n):
    con = connect(db)
    r = json.loads(con.execute("select result_json from judgment_issues where jid=?", (JID,)).fetchone()[0])
    r["dropped_count"] = n
    con.execute("update judgment_issues set result_json=? where jid=?", (json.dumps(r, ensure_ascii=False), JID))
    con.commit()
    con.close()


def test_j3_dropped_message(env):
    s, db = env
    store(db, MockClient(ai()))
    _dropped(db, 2)
    assert "另有 2 個爭點的整理與原文對不上，沒有顯示。" in get(s, JID)[1]
    _dropped(db, 0)
    assert "沒有顯示" not in get(s, JID)[1]


# ---------------------------------------------------------------- SPEC_V5 Phase U
from citecheck.judgment_view import BUTTON_REFRESH, BUTTON_RETRY  # noqa: E402


def test_u1_home_has_the_lookup_form(env):
    s, _ = env
    with urllib.request.urlopen(base(s) + "/") as r:
        html = r.read().decode("utf-8")
    assert 'action="/judgment"' in html and 'name="q"' in html
    assert html.count("<script") == 1 and "checked" not in html


def test_u1_judgment_page_has_the_lookup_form(env):
    s, _ = env
    html = get(s, JID)[1]
    assert 'action="/judgment"' in html and 'name="q"' in html
    assert 'id="f"' in html and html.count('id="f"') == 1 and html.count('id="go"') == 1


def test_u2_failed_has_retry_button_and_script(env):
    s, db = env
    store(db, MockClient("garbage"))
    html = get(s, JID)[1]
    assert "可以再試一次，或直接閱讀下方原文。" in html and BUTTON_RETRY in html
    assert 'action="/judgment/issues"' in html and html.count("<script") == 1 and BUTTON_TEXT not in html


def test_u2_too_long_has_no_button(env):
    s, db = env
    big = "TPSV,115,台上,9,20260101,1"
    con = connect(db)
    add(con, big, 9, text=full_text(["一、本件被上訴人主張：" + "甲" * 20_001 + "。"]))
    con.commit()
    build_index(con)
    con.close()
    store(db, MockClient(ai()), big)
    html = get(s, big)[1]
    assert STATUS_MESSAGE["too_long"] in html and 'action="/judgment/issues"' not in html and "<script" not in html


def test_u3_stale_result_notice(env, monkeypatch):
    s, db = env
    a = MockClient(ai())
    a.model = "A"
    store(db, a)
    monkeypatch.setenv("CITECHECK_MODEL", "B")
    html = get(s, JID)[1]
    assert "這份整理是用 A（issues_prompt 第 2 版）產生的，與目前的設定不同。" in html
    assert BUTTON_REFRESH in html and "看原文" in html and html.count('action="/judgment/issues"') == 1
    monkeypatch.setenv("CITECHECK_MODEL", "A")
    assert "與目前的設定不同" not in get(s, JID)[1]
    monkeypatch.delenv("CITECHECK_MODEL")
    assert "與目前的設定不同" not in get(s, JID)[1]


def test_u3_model_name_is_escaped(env, monkeypatch):
    s, db = env
    a = MockClient(ai())
    a.model = "<b>x</b>"
    store(db, a)
    monkeypatch.setenv("CITECHECK_MODEL", "B")
    html = get(s, JID)[1]
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html


def test_u4_two_simultaneous_posts_call_the_ai_once(env, monkeypatch):
    import time

    s, _ = env

    class Slow(MockClient):
        def complete(self, system, user, max_tokens=600):
            time.sleep(0.3)
            return super().complete(system, user, max_tokens)

    mc = Slow(ai())
    mc.model = "m"
    monkeypatch.setattr(srv_mod, "client_from_env", lambda: mc)
    threads = [threading.Thread(target=post_issues, args=(s, JID)) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert mc.api_calls == 1


# ---------------------------------------------------------------- docs/REVIEW_V5.md problems 1 and 5
def test_lookup_explains_why_nothing_was_found(env):
    from citecheck.lookup import LOOKUP_EMPTY, LOOKUP_UNPARSED
    from citecheck.report import ZH
    s, _ = env
    cases = {
        "113年度台上字第1號": ZH["JUDGMENT"]["DATA_NOT_COVERED"],          # fixture covers only year 115
        "TPSV,113,台上,1,20240101,1": ZH["JUDGMENT"]["DATA_NOT_COVERED"],
        "TPSM,115,台上,1,20260101,1": ZH["JUDGMENT"]["OUT_OF_SCOPE"],      # criminal division
        "臺灣高等法院115年度上字第1號判決": ZH["JUDGMENT"]["OUT_OF_SCOPE"],
        "": LOOKUP_EMPTY,
        "   ": LOOKUP_EMPTY,
        "隨便打的字": LOOKUP_UNPARSED,
    }
    for q, msg in cases.items():
        status, html = get(s, q)
        assert status == 200 and msg in html, q
        assert NOT_FOUND_MESSAGE not in html, q


def test_lookup_not_found_in_a_covered_year_keeps_the_old_wording_and_the_typed_text(env):
    from citecheck.report import ZH
    s, _ = env
    _, html = get(s, "115年度台上字第999號")
    assert NOT_FOUND_MESSAGE + ZH["NOTES"]["latest_year_note"] in html      # 115 is the latest covered year
    assert 'value="115年度台上字第999號"' in html
    lookup = html.index('id="lookup"')
    assert html.index(NOT_FOUND_MESSAGE) > lookup                            # shown next to the search box
    assert html.count("autofocus") == 1 and html.index("autofocus") > lookup


def test_lookup_input_is_escaped(env):
    s, _ = env
    _, html = get(s, '"><script>x</script>')
    assert "<script>x" not in html and "&lt;script&gt;x" in html


def test_home_page_without_a_lookup_keeps_focus_on_the_brief(env):
    s, _ = env
    with urllib.request.urlopen(base(s) + "/") as r:
        html = r.read().decode("utf-8")
    assert html.count("autofocus") == 1 and html.index("autofocus") < html.index('id="lookup"')
    assert 'class="error"' not in html


def test_judgment_page_legend_explains_other(env):
    from citecheck.server import OTHER_LEGEND
    s, _ = env
    _, html = get(s, JID)
    assert OTHER_LEGEND in html


# ---------------------------------------------------------------- prompt v2 quotes and rule checks (2026-11-18)
def ai_v2(supreme=True, vs="DISAGREE"):
    it = {"title": "契約是否有效",
          "appellant": {"summary": "主張契約無效", "quotes": ["2.1"]},
          "appellee": {"summary": "主張上訴人未給付價金", "quotes": ["1.1"]},
          "lower_court": {"summary": "認定契約有效", "quotes": ["3.1"]},
          "supreme_court": {"summary": "原審未詳查", "quotes": ["4.1"]} if supreme else None,
          "supreme_vs_lower": vs if supreme else "NOT_ADDRESSED", "favors": "APPELLANT" if supreme else "NONE"}
    return json.dumps({"plaintiff": "APPELLEE", "issues": [it]}, ensure_ascii=False)


def test_quoted_sentences_are_shown_and_marked(env):
    s, db = env
    assert store(db, MockClient(ai_v2())) == "ok"
    html = get(s, JID)[1]
    assert "「四、本院按契約是否有效，應依意思表示解釋，原審未詳查，自有可議。」" in html
    assert "<mark>四、本院按契約是否有效" in html and "看整段原文" in html


def test_outcome_line(env):
    s, _ = env
    assert "本案結果：原判決廢棄，發回更審" in get(s, JID)[1]
    assert "本案結果" not in get(s, "TPSV,115,台上,2,20260101,1")[1]            # a 裁定


def test_stance_check_warns_when_the_wording_disagrees(env):
    s, db = env
    assert store(db, MockClient(ai_v2(vs="AGREE"))) == "ok"
    html = get(s, JID)[1]
    assert "規則檢查：本院原文用語「可議」看起來是「不採原審」，與表中的「維持原審」不同" in html


def test_no_stance_warning_when_they_agree(env):
    s, db = env
    assert store(db, MockClient(ai_v2())) == "ok"
    assert "規則檢查：本院原文用語" not in get(s, JID)[1]


def test_uncovered_evaluation_is_listed(env):
    s, db = env
    assert store(db, MockClient(ai_v2(supreme=False))) == "ok"
    html = get(s, JID)[1]
    assert "表中可能漏了爭點" in html and "（不採原審）" in html


def test_v1_result_keeps_its_favors_label(env):
    s, db = env
    con = connect(db)
    idx = con.execute("SELECT idx FROM segments WHERE jid=? AND text LIKE '四、%'", (JID,)).fetchone()[0]
    cell = {"summary": "原審未詳查", "paras": [idx]}
    res = {"plaintiff": None, "plaintiff_ai": "APPELLEE", "plaintiff_rule": None, "dropped_count": 0,
           "issues": [{"title": "契約是否有效", "appellant": None, "appellee": None, "lower_court": cell,
                       "supreme_court": cell, "supreme_vs_lower": "DISAGREE", "favors": "APPELLANT", "notes": []}]}
    con.execute("INSERT INTO judgment_issues(jid, status, model, prompt_version, segment_rules_version, created_at, "
                "result_json) VALUES(?,?,?,?,?,?,?)", (JID, "ok", "A", 1, 4, "2026", json.dumps(res, ensure_ascii=False)))
    con.commit()
    con.close()
    html = get(s, JID)[1]
    assert "有利：上訴人" in html and "issues_prompt 第 1 版" in html and "<details><summary>看原文</summary>" in html
