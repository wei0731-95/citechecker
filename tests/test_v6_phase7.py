"""SPEC_V6 Phase 7: estimated cost from user-entered prices; the demo database export."""
import json

from citecheck.db import connect, set_meta
from citecheck.demo_db import export_demo_db
from citecheck.index import build_index, has_fts
from citecheck.models import RunStats
from citecheck.report import estimate_cost, stats_line
from citecheck.verify import covered_years, imported_months

from test_phase_f import FULL, add_judgment


def test_no_price_no_cost(monkeypatch):
    monkeypatch.delenv("CITECHECK_PRICE_IN", raising=False)
    monkeypatch.delenv("CITECHECK_PRICE_OUT", raising=False)
    assert estimate_cost(1_000_000, 1_000_000) is None
    assert "估計費用" not in stats_line(RunStats(input_tokens=10, output_tokens=5))


def test_cost_uses_the_entered_prices(monkeypatch):
    monkeypatch.setenv("CITECHECK_PRICE_IN", "2")
    monkeypatch.setenv("CITECHECK_PRICE_OUT", "8")
    assert estimate_cost(500_000, 100_000) == 1.8
    line = stats_line(RunStats(input_tokens=500_000, output_tokens=100_000, cost_usd=1.8))
    assert "輸入 500,000 token" in line and "US$1.8000" in line


def test_bad_price_is_ignored(monkeypatch):
    monkeypatch.setenv("CITECHECK_PRICE_IN", "abc")
    monkeypatch.setenv("CITECHECK_PRICE_OUT", "1")
    assert estimate_cost(1, 1) is None


def test_demo_db_keeps_only_the_chosen_years(tmp_path):
    src = tmp_path / "src.db"
    c = connect(src)
    c.execute("INSERT INTO laws(law_name, modified_date) VALUES('民法','2025')")
    c.execute("INSERT INTO articles VALUES('民法','1','x')")
    add_judgment(c, "TPSV,115,台上,7,20260101,1", full=FULL, year=115, no=7)
    add_judgment(c, "TPSV,110,台上,9,20210101,1", full=FULL.replace("115年度", "110年度"), year=110, no=9)
    c.execute("UPDATE judgments SET month='202101' WHERE year=110")
    set_meta(c, "months_imported", json.dumps(["202101", "202601"]))
    c.commit()
    build_index(c)
    c.close()
    r = export_demo_db(src, tmp_path / "demo.db", [115])
    d = connect(tmp_path / "demo.db")
    assert r["judgments"] == 1 and [x[0] for x in d.execute("SELECT jid FROM judgments")] == ["TPSV,115,台上,7,20260101,1"]
    assert d.execute("SELECT COUNT(*) FROM articles").fetchone()[0] == 1
    assert d.execute("SELECT COUNT(*) FROM passages WHERE jid NOT LIKE 'TPSV,115%'").fetchone()[0] == 0
    assert imported_months(d) == ["202601"] and covered_years(imported_months(d)) == {115}
    assert has_fts(d)
    # the source is untouched
    s = connect(src)
    assert s.execute("SELECT COUNT(*) FROM judgments").fetchone()[0] == 2


def test_parallel_calls_both_survive_a_rejected_setting(monkeypatch, capsys):
    """Seen while measuring sample 07: two parallel calls were both refused for `temperature`; the
    second one crashed with KeyError when it tried to drop the setting the first had already dropped."""
    import io
    import threading
    import urllib.error

    from citecheck.llm import OpenAIClient
    from test_judge import _Resp

    gate = threading.Barrier(2)

    def fake_urlopen(req, timeout):
        body = json.loads(req.data.decode("utf-8"))
        if "temperature" in body:
            gate.wait(timeout=5)                      # both requests are refused before either retries
            raise urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO(b'{"error":"temperature unsupported"}'))
        return _Resp({"choices": [{"message": {"content": "ok"}}]})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("time.sleep", lambda s: None)
    c = OpenAIClient("m", "K")
    out = []
    ts = [threading.Thread(target=lambda: out.append(c.complete("s", "u"))) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert out == ["ok", "ok"] and "temperature" not in c._optional
    assert capsys.readouterr().err.count("不接受 temperature") == 1


def test_tokens_are_counted_per_report_when_the_client_is_reused(tmp_path):
    """eval/cost_measure.py reuses one API client for many briefs: each report counts only its own tokens."""
    from citecheck.extract import Lexicon
    from citecheck.llm import CachingClient, MockClient
    from citecheck.report import build_report

    class Counting(MockClient):
        def complete(self, system, user, max_tokens=600):
            self.input_tokens = getattr(self, "input_tokens", 0) + 100
            self.output_tokens = getattr(self, "output_tokens", 0) + 10
            return super().complete(system, user, max_tokens)

    c = connect(tmp_path / "t.db")
    c.execute("INSERT INTO laws(law_name, modified_date) VALUES('民法','2025')")
    c.execute("INSERT INTO articles VALUES('民法','184','因故意或過失，不法侵害他人之權利者，負損害賠償責任。')")
    c.commit()
    lex = Lexicon({"民法": "民法"}, {}, {"台上"})
    base = Counting(json.dumps({"relation": "CONSISTENT", "confidence": 0.9}))
    brief = "依民法第184條規定，因故意或過失不法侵害他人權利者，應負損害賠償責任。"
    first = build_report(brief, "x", c, lex, CachingClient(base, "m", tmp_path / "cache")).stats
    again = build_report(brief, "x", c, lex, CachingClient(base, "m", tmp_path / "cache")).stats
    n = first.api_calls
    assert n >= 1 and (first.input_tokens, first.output_tokens) == (100 * n, 10 * n)
    assert again.api_calls == 0 and (again.input_tokens, again.output_tokens) == (0, 0)


def test_eval_gives_each_item_its_own_call_cap(tmp_path):
    """Found with the local model on an empty cache: one shared counter reached MAX_API_CALLS_PER_CHECK
    part-way through v2, and the statute items at the end were never run."""
    from citecheck.evaluate import evaluate
    from citecheck.extract import Lexicon
    from citecheck.judge import MAX_API_CALLS_PER_CHECK
    from citecheck.llm import CachingClient, MockClient

    c = connect(tmp_path / "t.db")
    c.execute("INSERT INTO laws(law_name, modified_date) VALUES('民法','2025')")
    c.execute("INSERT INTO articles VALUES('民法','184','因故意或過失，不法侵害他人之權利者，負損害賠償責任。')")
    c.commit()
    shared = CachingClient(MockClient(json.dumps({"relation": "CONSISTENT", "confidence": 0.9})), "m", tmp_path / "cache")
    shared.api_calls = MAX_API_CALLS_PER_CHECK                       # as if earlier items had used the whole cap
    row = {"id": "S1", "brief_text": "依民法第184條規定，因故意或過失不法侵害他人權利者，應負損害賠償責任。",
           "citations": [{"type": "STATUTE", "raw": "民法第184條", "gold_status": "FOUND", "gold_statute_l2": "MATCHES"}]}
    metrics, errors = evaluate([row], c, Lexicon({"民法": "民法"}, {}, {"台上"}), shared)
    assert metrics["statute_l2"]["confusion_matrix"]["MATCHES"]["MATCHES"] == 1, errors
