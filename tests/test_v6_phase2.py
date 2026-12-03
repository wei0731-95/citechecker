"""SPEC_V6 Phase 2: a failed AI call degrades one item instead of the whole check; offline demo mode."""
import json
import threading
import urllib.parse
import urllib.request

import pytest

from citecheck import judge
from citecheck.db import connect, set_meta
from citecheck.extract import Lexicon
from citecheck.index import build_index
from citecheck.llm import (CachingClient, LLMCallError, LLMConfigError, MockClient, OfflineClient,
                           client_from_env)
from citecheck.models import L2Label
from citecheck.report import build_report, render_html

from test_phase_f import FULL, add_judgment, compare_reply, quoted
from test_server import ROOT, base

LEX = Lexicon({}, {}, {"台上"})
BRIEF_ONE = "按出賣人就買賣標的物有瑕疵時應負擔保責任，最高法院115年度台上字第7號判決意旨參照。"
BRIEF_TWO = ("按出賣人就買賣標的物有瑕疵時應負擔保責任，最高法院115年度台上字第7號判決意旨參照。"
             "又買受人主張瑕疵者應負舉證責任，最高法院115年度台上字第8號判決意旨參照。")


@pytest.fixture()
def con(tmp_path):
    c = connect(tmp_path / "t.db")
    add_judgment(c, "TPSV,115,台上,7,20260101,1")
    add_judgment(c, "TPSV,115,台上,8,20260101,1", no=8)
    set_meta(c, "months_imported", json.dumps(["202601", "202602"]))
    c.commit()
    build_index(c)
    return c


class FailingClient(MockClient):
    """Answers like MockClient, but call number `fail_at` (1-based) raises `exc`."""

    def __init__(self, responses, fail_at, exc):
        super().__init__(responses)
        self.fail_at, self.exc = fail_at, exc

    def complete(self, system, user, max_tokens=600):
        if len(self.calls) + 1 == self.fail_at:
            self.calls.append((system, user))
            raise self.exc
        return super().complete(system, user, max_tokens)


# ---------------------------------------------------------------- 2.1 degrade, do not crash
def test_run_limited_turns_a_call_error_into_none_and_counts_it():
    client = MockClient("x")

    def fn(i):
        if i == 1:
            raise LLMCallError("timeout")
        return i

    res, skipped = judge.run_limited([0, 1, 2], fn, client, max_workers=1, cap=100)
    assert res == [0, None, 2] and skipped == []
    assert client.llm_errors == 1 and client.llm_error_message == "LLMCallError"


def test_run_limited_stops_submitting_after_a_config_error():
    client = MockClient("x")

    def fn(i):
        if i == 0:
            raise LLMConfigError("401")
        return i

    res, skipped = judge.run_limited([0, 1, 2], fn, client, max_workers=1, cap=100)
    assert res[0] is None and skipped == [1, 2]
    assert client.llm_errors == 1


def test_comparison_error_marks_that_citation_uncertain_and_the_report_says_so(con):
    # call 1 = preparation of judgment 7, call 2 = preparation of 8, call 3 = first comparison (fails)
    m = FailingClient([quoted(), quoted(), compare_reply()], fail_at=3, exc=LLMCallError("boom"))
    r = build_report(BRIEF_TWO, "x", con, LEX, m)
    labels = [j.l2_label for j in r.judgments]
    assert L2Label.UNCERTAIN in labels and L2Label.COURT_HOLDING in labels
    assert r.stats.llm_errors == 1 and r.stats.llm_error_message == "LLMCallError"
    html = render_html(r)
    assert "AI 服務呼叫沒有完成" in html and "字號與條號的查核結果不受影響" in html


def test_preparation_error_never_gives_green(con):
    m = FailingClient([quoted(), compare_reply()], fail_at=1, exc=LLMCallError("boom"))
    r = build_report(BRIEF_ONE, "x", con, LEX, m)
    assert r.judgments[0].l2_label != L2Label.COURT_HOLDING
    assert r.stats.llm_errors == 1


def test_config_error_mid_check_leaves_the_rest_not_run(con, monkeypatch):
    monkeypatch.setattr(judge, "MAX_PARALLEL_CALLS", 1)
    m = FailingClient([quoted()], fail_at=1, exc=LLMConfigError("401"))
    r = build_report(BRIEF_TWO, "x", con, LEX, m)
    assert all(j.l2_label in (L2Label.NOT_RUN, L2Label.UNCERTAIN) for j in r.judgments)
    # calls already in flight may finish; after the error no comparison call is ever sent
    assert all(system != judge.SYSTEM_PROMPT for system, _ in m.calls)
    assert r.stats.llm_errors >= 1


def test_error_message_keeps_only_class_and_status():
    client = MockClient("x")
    e = LLMCallError("OpenAI API 呼叫失敗：body text that might echo the brief")
    e.status = 429
    judge.run_limited([0], lambda i: (_ for _ in ()).throw(e), client, max_workers=1, cap=10)
    assert client.llm_error_message == "LLMCallError（HTTP 429）"


@pytest.fixture()
def srv(tmp_path, monkeypatch):
    from citecheck.server import make_server
    db = tmp_path / "t.db"
    c = connect(db)
    set_meta(c, "months_imported", json.dumps(["202601", "202602"]))
    c.commit()
    c.close()
    monkeypatch.chdir(ROOT)
    server = make_server("127.0.0.1", 0, db)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def test_unexpected_error_in_check_returns_the_form_not_a_blank_page(srv, monkeypatch, capfd):
    import citecheck.server as server_mod

    def boom(*a, **k):
        raise ValueError("secret brief text")

    monkeypatch.setattr(server_mod, "build_report", boom)
    data = urllib.parse.urlencode({"text": "依民法第184條請求。"}).encode("utf-8")
    with urllib.request.urlopen(urllib.request.Request(base(srv) + "/check", data=data)) as resp:
        html = resp.read().decode("utf-8")
        assert resp.status == 200
    assert server_mod.MSG_CHECK_FAILED in html and "依民法第184條請求。" in html
    err = capfd.readouterr().err
    assert "ValueError" in err and "secret brief text" not in err


# ---------------------------------------------------------------- 2.2 offline demo mode
def test_offline_client_needs_no_key(monkeypatch):
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CITECHECK_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CITECHECK_OFFLINE", "1")
    monkeypatch.setenv("CITECHECK_MODEL", "m")
    c = client_from_env()
    assert isinstance(c, OfflineClient) and c.model == "m"
    monkeypatch.delenv("CITECHECK_MODEL")
    with pytest.raises(LLMConfigError):
        client_from_env()


def test_offline_serves_cache_hits_and_degrades_misses(con, tmp_path):
    online = CachingClient(MockClient([quoted(), compare_reply()]), "m", tmp_path / "cache")
    first = build_report(BRIEF_ONE, "x", con, LEX, online)
    assert first.judgments[0].l2_label == L2Label.COURT_HOLDING and online.api_calls == 2

    con2 = connect(tmp_path / "t.db")       # same database: the preparation is already stored
    offline = CachingClient(OfflineClient("m"), "m", tmp_path / "cache")
    again = build_report(BRIEF_ONE, "x", con2, LEX, offline)
    assert again.judgments[0].l2_label == L2Label.COURT_HOLDING
    assert offline.api_calls == 0 and again.stats.llm_errors == 0

    miss = build_report(BRIEF_TWO, "x", con2, LEX, offline)       # judgment 8 was never cached
    assert offline.api_calls == 0 and miss.stats.llm_errors >= 1
    assert "離線模式" in miss.stats.llm_error_message
    assert miss.judgments[1].l2_label != L2Label.COURT_HOLDING


def test_prewarm_second_run_makes_no_calls(con, tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from citecheck import cli
    brief = tmp_path / "b.txt"
    brief.write_text(BRIEF_ONE, encoding="utf-8")
    calls = MockClient([quoted(), compare_reply()])
    monkeypatch.setattr("citecheck.llm.client_from_env", lambda: type("C", (), {
        "model": "m", "complete": lambda self, s, u, max_tokens=600: calls.complete(s, u, max_tokens)})())
    monkeypatch.setattr("citecheck.llm.DEFAULT_CACHE_DIR", tmp_path / "cache")
    monkeypatch.chdir(ROOT)
    db = tmp_path / "t.db"
    runner = CliRunner()
    r1 = runner.invoke(cli.app, ["prewarm", str(brief), "--db", str(db)])
    assert r1.exit_code == 0, r1.output
    r2 = runner.invoke(cli.app, ["prewarm", str(brief), "--db", str(db)])
    assert r2.exit_code == 0 and "合計 API 呼叫 0 次" in r2.output and "可以離線展示" in r2.output
