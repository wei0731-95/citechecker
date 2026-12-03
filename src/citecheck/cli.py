from pathlib import Path

import typer

from .db import DEFAULT_DB, connect
from .ingest_judgments import ingest_judgments as _ij
from .ingest_laws import ingest_laws as _il
from .verify import covered_years, imported_months

app = typer.Typer(help="書狀引用查核器")


@app.command("ingest-laws")
def ingest_laws_cmd(path: Path):
    typer.echo(_il(path))


@app.command("ingest-judgments")
def ingest_judgments_cmd(path: Path):
    typer.echo(_ij(path))
    typer.echo("請接著執行 citecheck build-index")


@app.command("export-demo-db")
def export_demo_db_cmd(
    years: list[int] = typer.Option(..., "--years", help="要保留的案號年度（民國），可重複，例如 --years 114 --years 115"),
    out: Path = typer.Option(Path("data/demo.db"), "--out", help="輸出檔"),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="來源資料庫"),
):
    """SPEC_V6 7.3: all laws + only the judgments of the given case years."""
    from .demo_db import export_demo_db
    from .verify import covered_years

    r = export_demo_db(db, out, years)
    typer.echo(f"已輸出 {out}：裁判 {r['judgments']} 份、全文索引 {r['fts_passages']} 段、"
               f"{r['bytes'] / 1024 / 1024:.0f} MB；完整涵蓋的案號年度："
               f"{'、'.join(str(y) for y in sorted(covered_years(r['months']))) or '無'}")


@app.command("build-index")
def build_index_cmd(rebuild: bool = typer.Option(False, "--rebuild", help="清空 segments／passages 重做"),
                    db: Path = typer.Option(DEFAULT_DB, "--db", help="資料庫路徑")):
    from .index import build_index
    from .segment import SEGMENT_RULES_VERSION

    con = connect(db)
    r = build_index(con, rebuild)
    typer.echo(f"切段規則版本 {SEGMENT_RULES_VERSION}：本次新建索引 {r['indexed_now']} 份，"
               f"先前已有 {r['already_indexed']} 份{'（已清空重做）' if r['rebuilt'] else ''}")
    typer.echo(f"全文索引（passages_fts）已重建：{r['fts_passages']} 個段落")


@app.command("eval-suggest")
def eval_suggest_cmd(testset: Path, db: Path = typer.Option(DEFAULT_DB, "--db", help="資料庫路徑"),
                     with_llm: bool = typer.Option(False, "--with-llm", help="跑完整的相近裁判流程（需要 API）"),
                     out: Path = typer.Option(None, "--out", help="--with-llm 的輸出資料夾")):
    """金標為 COURT_HOLDING 的題目：只用主張句查全文索引，金標裁判落在前 5／20 名的題數（不呼叫 API）。

    加 --with-llm：把每題當成「字號查不到」，跑完整的相近裁判流程（SPEC_V3 V4），結果寫到 --out。"""
    from .evaluate import eval_suggest, eval_suggest_llm, load_testset, write_suggest_results
    from .extract import build_lexicon
    from .index import IndexNotReady

    if with_llm:
        from .llm import CachingClient, LLMConfigError, client_from_env
        if out is None:
            typer.echo("加上 --with-llm 時必須指定 --out。", err=True)
            raise typer.Exit(2)
        try:
            base = client_from_env()
        except LLMConfigError as e:
            typer.echo(f"{e}。請設定後再執行，或拿掉 --with-llm。", err=True)
            raise typer.Exit(2)
        client = CachingClient(base, base.model)
        con = connect(db)
        lex = build_lexicon(con, Path("data/law_aliases.json"), Path("data/case_words_tps_civil.json"))
        try:
            m, extra = eval_suggest_llm(load_testset(testset), con, lex, client)
        except IndexNotReady as e:
            typer.echo(str(e), err=True)
            raise typer.Exit(2)
        write_suggest_results(m, extra, out)
        typer.echo(f"題數 {m['items']}；至少列出 1 筆 {m['items_with_any']} 題；金標裁判在列出結果中 {m['gold_in_similar']} 題"
                   f"（AI 標註，未經人工複核）")
        typer.echo(f"列出 {m['listed']} 筆，其中不是金標裁判 {m['listed_not_gold']} 筆；已輸出至 {out}")
        return

    con = connect(db)
    lex = build_lexicon(con, Path("data/law_aliases.json"), Path("data/case_words_tps_civil.json"))
    try:
        r = eval_suggest(load_testset(testset), con, lex)
    except IndexNotReady as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2)
    typer.echo(f"金標 L2 為 COURT_HOLDING 的判決引用 {r['total']} 題（其中 {r['not_found']} 題的金標裁判不在全文索引或主張句不足）")
    typer.echo(f"金標裁判落在前 5／20 名：{r['top5']}／{r['top20']} 題（AI 標註，未經人工複核）")


@app.command()
def stats():
    con = connect(DEFAULT_DB)

    def q(sql):
        return con.execute(sql).fetchone()[0]

    meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
    from .report import STALE_LAWS_LINE, laws_age_days
    age = laws_age_days(meta.get("laws_update_date"))
    if age is not None and age > 90:
        typer.echo(f"提醒：{STALE_LAWS_LINE}（距上次更新 {age} 天）")
    typer.echo(f"法規數（現行）: {q('SELECT COUNT(*) FROM laws WHERE repealed=0')}")
    typer.echo(f"法規數（已廢止）: {q('SELECT COUNT(*) FROM laws WHERE repealed=1')}")
    typer.echo(f"條文數: {q('SELECT COUNT(*) FROM articles')}")
    typer.echo(f"判決數: {q('SELECT COUNT(*) FROM judgments')}")
    typer.echo(f"法規資料日期: {meta.get('laws_update_date', '-')}")
    typer.echo(f"案號年度範圍: {meta.get('year_min', '-')} ~ {meta.get('year_max', '-')}")
    typer.echo(f"裁判日期範圍: {meta.get('date_min', '-')} ~ {meta.get('date_max', '-')}")
    months = imported_months(con)
    typer.echo(f"已匯入月份: {', '.join(months) if months else '-'}")
    if months:
        lo, hi = int(months[0][:4]) * 12 + int(months[0][4:]) - 1, int(months[-1][:4]) * 12 + int(months[-1][4:]) - 1
        have = set(months)
        missing = [f"{i // 12:04d}{i % 12 + 1:02d}" for i in range(lo, hi + 1)
                   if f"{i // 12:04d}{i % 12 + 1:02d}" not in have]
        typer.echo(f"缺漏月份（最早到最晚之間）: {', '.join(missing) if missing else '無'}")
        counts = dict(con.execute("SELECT month, COUNT(*) FROM judgments GROUP BY month").fetchall())
        vals = sorted(counts.values())
        median = (vals[len(vals) // 2] if len(vals) % 2 else (vals[len(vals) // 2 - 1] + vals[len(vals) // 2]) / 2)
        low = [m for m in months if counts.get(m, 0) < median / 2]
        typer.echo(f"裁判筆數低於各月中位數一半的月份: {', '.join(low) if low else '無'}")
    typer.echo(f"已涵蓋的案號年度: {', '.join(str(y) for y in sorted(covered_years(months))) or '無'}")


@app.command()
def check(
    brief: Path,
    out: Path = typer.Option(..., "--out", help="輸出資料夾"),
    no_l2: bool = typer.Option(False, "--no-l2", help="只做 L1，不執行 L2"),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="資料庫路徑"),
    word: bool = typer.Option(False, "--word", help="另外輸出 Word 註解版 report_comments.docx"),
):
    from collections import Counter

    from .llm import CachingClient, LLMConfigError, client_from_env

    from .extract import build_lexicon
    from .report import build_report, read_brief, write_html, write_json

    client = None
    if not no_l2:
        try:
            base = client_from_env()
        except LLMConfigError as e:
            typer.echo(f"{e}。請設定後再執行，或加上 --no-l2 只做 L1。", err=True)
            raise typer.Exit(2)
        client = CachingClient(base, base.model)
    con = connect(db)
    lex = build_lexicon(con, Path("data/law_aliases.json"), Path("data/case_words_tps_civil.json"))
    from .index import IndexNotReady
    try:
        report = build_report(read_brief(brief), str(brief), con, lex, client)
    except IndexNotReady as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2)
    path = write_json(report, out)
    html_path = write_html(report, out)
    typer.echo(f"法條引用 {len(report.statutes)} 筆：{dict(Counter(s.status.value for s in report.statutes))}")
    typer.echo(f"判決引用 {len(report.judgments)} 筆：{dict(Counter(j.status.value for j in report.judgments))}")
    if client:
        typer.echo(f"L2：{dict(Counter(j.l2_label.value for j in report.judgments))}")
    from .report import stats_line
    typer.echo(stats_line(report.stats))
    for w in report.warnings:
        typer.echo(f"警告：{w}")
    if word:
        from .export_docx import build_docx
        source = brief.read_bytes() if brief.suffix.lower() == ".docx" else None
        docx_path = Path(out) / "report_comments.docx"
        docx_path.write_bytes(build_docx(report, source))
        html_path = f"{html_path}、{docx_path}"
    typer.echo(f"已輸出：{path}、{html_path}")


@app.command("prewarm")
def prewarm_cmd(briefs: list[Path], db: Path = typer.Option(DEFAULT_DB, "--db", help="資料庫路徑")):
    """展示前先跑一次含內容比對的查核，把 AI 回應存進快取（SPEC_V6 Phase 2.2）。

    之後用 CITECHECK_OFFLINE=1 啟動，就能不連網重現同樣的結果。第二次執行應該是 0 次 API 呼叫。
    """
    from .extract import build_lexicon
    from .index import IndexNotReady
    from .llm import CachingClient, LLMConfigError, client_from_env
    from .report import build_report, read_brief

    try:
        base = client_from_env()
    except LLMConfigError as e:
        typer.echo(f"{e}。prewarm 需要 API。", err=True)
        raise typer.Exit(2)
    con = connect(db)
    lex = build_lexicon(con, Path("data/law_aliases.json"), Path("data/case_words_tps_civil.json"))
    total_calls = total_errors = 0
    for brief in briefs:
        client = CachingClient(base, base.model)
        try:
            report = build_report(read_brief(brief), str(brief), con, lex, client)
        except IndexNotReady as e:
            typer.echo(str(e), err=True)
            raise typer.Exit(2)
        st = report.stats
        total_calls += st.api_calls
        total_errors += st.llm_errors
        typer.echo(f"{brief}：API 呼叫 {st.api_calls} 次、快取命中 {st.cache_hits} 次、"
                   f"失敗 {st.llm_errors} 次、耗時 {st.seconds} 秒")
    typer.echo(f"合計 API 呼叫 {total_calls} 次、失敗 {total_errors} 次。"
               + ("快取已完整，可以離線展示。" if total_calls == 0 and total_errors == 0 else "再執行一次，確認變成 0 次。"))
    if total_errors:
        raise typer.Exit(1)


@app.command("eval")
def eval_cmd(
    testset: Path,
    out: Path = typer.Option(..., "--out", help="輸出資料夾"),
    no_l2: bool = typer.Option(False, "--no-l2", help="只評 L1，不執行 L2"),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="資料庫路徑"),
):
    from .evaluate import evaluate, load_testset, write_results
    from .extract import build_lexicon
    from .llm import CachingClient, LLMConfigError, client_from_env

    client = None
    if not no_l2:
        try:
            base = client_from_env()
        except LLMConfigError as e:
            typer.echo(f"{e}。請設定後再執行，或加上 --no-l2 只做 L1。", err=True)
            raise typer.Exit(2)
        client = CachingClient(base, base.model)
    con = connect(db)
    lex = build_lexicon(con, Path("data/law_aliases.json"), Path("data/case_words_tps_civil.json"))
    from .index import IndexNotReady
    try:
        metrics, errors = evaluate(load_testset(testset), con, lex, client)
    except IndexNotReady as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2)
    write_results(metrics, errors, out)
    fmt = lambda m: "-" if m["rate"] is None else f"{m['rate']:.1%} ({m['num']}/{m['den']})"
    typer.echo(f"抽取召回率：{fmt(metrics['extraction_recall'])}")
    typer.echo(f"L1 正確率：{fmt(metrics['l1_accuracy'])}（略過 {metrics['skipped_not_covered']} 筆：年度未涵蓋）")
    for label, key in (("尚未施行標記符合", "not_in_force_match"), ("其他依據抽取符合", "other_authorities_match"),
                       ("未辨識句子符合", "unrecognized_match"), ("引號比對正確率", "quote_accuracy")):
        if metrics[key]["den"]:
            typer.echo(f"{label}：{fmt(metrics[key])}")
    if metrics["l2"]:
        typer.echo(f"L2 問題偵測召回率：{fmt(metrics['l2']['problem_detection_recall'])}")
        typer.echo(f"L2 誤報率：{fmt(metrics['l2']['false_alarm_rate'])}")
        typer.echo(f"L2 不確定率：{fmt(metrics['l2']['uncertain_rate'])}")
        typer.echo(f"綠色精確率：{fmt(metrics['l2']['green_precision'])}（AI 標註，未經人工複核）")
        typer.echo(f"有效判斷率：{fmt(metrics['l2']['valid_judgment_rate'])}")
        typer.echo(f"逐題標籤正確率：{fmt(metrics['l2']['label_accuracy'])}")
        if metrics["statute_l2"]:
            typer.echo(f"法條不符偵測率：{fmt(metrics['statute_l2']['mismatch_detection_rate'])}")
            typer.echo(f"法條誤報率：{fmt(metrics['statute_l2']['false_alarm_rate'])}")
    typer.echo(f"錯誤 {len(errors)} 筆，已輸出至 {out}")


@app.command()
def serve(port: int = typer.Option(8000, "--port", help="埠號"),
          host: str = typer.Option("127.0.0.1", "--host", help="綁定位址；在 Docker 內用 0.0.0.0"),
          db: Path = typer.Option(DEFAULT_DB, "--db", help="資料庫路徑")):
    """啟動本機網頁（貼上書狀、取得報告）。"""
    from .server import serve as _serve

    _serve(host, port, db)


@app.command("eval-retrieval")
def eval_retrieval_cmd(testset: Path, db: Path = typer.Option(DEFAULT_DB, "--db", help="資料庫路徑")):
    """金標段落落在 BM25 前 1／3／5／10 名的題數（不呼叫 API；TOP_K 不因結果而改）。"""
    from .evaluate import eval_retrieval, load_testset
    from .extract import build_lexicon
    from .index import IndexNotReady

    con = connect(db)
    lex = build_lexicon(con, Path("data/law_aliases.json"), Path("data/case_words_tps_civil.json"))
    try:
        r = eval_retrieval(load_testset(testset), con, lex)
    except IndexNotReady as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2)
    typer.echo(f"有金標段落的判決引用 {r['total']} 題（其中 {r['not_found']} 題的金標段落不在任何 passage 內或未抽取）")
    typer.echo(f"金標段落落在前 1／3／5／10 名：{r['top1']}／{r['top3']}／{r['top5']}／{r['top10']} 題")


@app.command("prep-samples")
def prep_samples_cmd(db: Path = typer.Option(DEFAULT_DB, "--db", help="資料庫路徑")):
    """對切段樣本的 40 份裁判做轉述句整理，輸出到 docs/quoted_samples/（需要 API 金鑰）。"""
    import glob
    import os

    from .index import IndexNotReady, check_index_ready
    from .llm import CachingClient, LLMConfigError, client_from_env
    from .prep import ensure_prepared, load_quotes, split_sentences

    try:
        base = client_from_env()
    except LLMConfigError as e:
        typer.echo(f"{e}。prep-samples 需要 API，未執行。", err=True)
        raise typer.Exit(2)
    client = CachingClient(base, base.model)
    jids = []
    for d in ("docs/segment_samples", "docs/segment_samples_ruling"):
        for p in sorted(glob.glob(d + "/TPSV_*.txt")):
            jids.append(",".join(os.path.basename(p)[:-4].split("_")))
    con = connect(db)
    try:
        check_index_ready(con, jids)
    except IndexNotReady as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2)
    out_dir = Path("docs/quoted_samples")
    out_dir.mkdir(parents=True, exist_ok=True)
    for jid in jids:
        ok = ensure_prepared(jid, con, client)
        quotes = load_quotes(con, jid)
        lines = [f"# {jid}（整理{'成功' if ok else '失敗'}）", ""]
        for seq, text in con.execute(
                "SELECT seq, text FROM passages WHERE jid=? AND role='SUPREME_COURT' ORDER BY seq", (jid,)):
            for k, sent in enumerate(split_sentences(text)):
                sp = quotes.get((seq, k))
                lines.append((f">>{sp} " if sp else "") + sent)
            lines.append("")
        (out_dir / (jid.replace(",", "_") + ".txt")).write_text("\n".join(lines), encoding="utf-8")
    typer.echo(f"已輸出 {len(jids)} 份到 {out_dir}")


ISSUES_ENV_HELP = ("需要設定環境變數：CITECHECK_MODEL，以及 ANTHROPIC_API_KEY（CITECHECK_PROVIDER 未設定或為 anthropic）"
                   "或 OPENAI_API_KEY（CITECHECK_PROVIDER=openai）")


@app.command("issues")
def issues_cmd(query: str = typer.Argument(..., help="字號（例如 115年度台上字第114號）或 JID"),
               db: Path = typer.Option(DEFAULT_DB, "--db", help="資料庫路徑")):
    """印出一件判決的爭點對照表（沒有結果就用 AI 產生，需要 API 環境變數）。"""
    from .extract import build_lexicon
    from .index import segments_of
    from .issues import ensure_issues, format_text, load_issues
    from .llm import CachingClient, LLMConfigError, client_from_env
    from .lookup import resolve

    con = connect(db)
    lex = build_lexicon(con, Path("data/law_aliases.json"), Path("data/case_words_tps_civil.json"))
    found = resolve(con, lex, query)
    if not found:
        typer.echo("在最高法院民事裁判的公開資料中查不到這個字號。", err=True)
        raise typer.Exit(1)
    if len(found) > 1:
        typer.echo("對應到多件，請改用 JID：", err=True)
        for f in found:
            typer.echo(f"  {f.jid}　{f.display}", err=True)
        raise typer.Exit(1)
    f = found[0]
    if f.doc_kind != "判決":
        typer.echo("這是裁定，通常只有最高法院的理由，不提供爭點對照。")
        raise typer.Exit(0)
    stored = load_issues(con, f.jid)
    if not (stored and stored["status"] == "ok"):
        try:
            base = client_from_env()
        except LLMConfigError as e:
            typer.echo(f"{e}。{ISSUES_ENV_HELP}", err=True)
            raise typer.Exit(2)
        status = ensure_issues(con, f.jid, CachingClient(base, base.model))
        if status != "ok":
            typer.echo({"failed": "爭點整理沒有成功，請直接閱讀原文。",
                        "too_long": "這份裁判太長，沒有整理爭點，請直接閱讀原文。",
                        None: "這件判決沒有切段資料，請先執行 citecheck build-index。"}[status], err=True)
            raise typer.Exit(1)
        stored = load_issues(con, f.jid)
    typer.echo(format_text(f.jid, stored["result"], segments_of(con, f.jid)))


@app.command("issues-samples")
def issues_samples_cmd(n: int = typer.Option(20, "--n", help="抽樣份數"),
                       seed: int = typer.Option(42, "--seed", help="亂數種子"),
                       db: Path = typer.Option(DEFAULT_DB, "--db", help="資料庫路徑"),
                       out: Path = typer.Option(Path("docs/issues_samples"), "--out", help="輸出資料夾")):
    """抽樣判決產生爭點整理，寫到 docs/issues_samples/（需要 API 金鑰）。"""
    from .issues import write_samples
    from .llm import CachingClient, LLMConfigError, client_from_env

    try:
        base = client_from_env()
    except LLMConfigError as e:
        typer.echo(f"{e}。{ISSUES_ENV_HELP}。issues-samples 需要 API，未執行。", err=True)
        raise typer.Exit(2)
    client = CachingClient(base, base.model)
    con = connect(db)
    summary = write_samples(con, client, out, n, seed)
    typer.echo(summary)


@app.command("issues-review")
def issues_review_cmd(n: int = typer.Option(20, "--n", help="抽樣份數（與 issues-samples 相同的抽樣）"),
                      seed: int = typer.Option(42, "--seed", help="亂數種子"),
                      db: Path = typer.Option(DEFAULT_DB, "--db", help="資料庫路徑"),
                      out: Path = typer.Option(Path("docs/issues_samples"), "--out", help="輸出資料夾")):
    """用另一個 AI 模型逐格複核爭點表的忠實率與涵蓋率，寫到 _review.jsonl 與 _review.md（需要 API 金鑰）。"""
    import os

    from .issues_review import review_samples
    from .llm import CachingClient, LLMConfigError, review_client_from_env

    try:
        base = review_client_from_env()
    except LLMConfigError as e:
        typer.echo(f"{e}。issues-review 需要另一個模型：設定 CITECHECK_REVIEW_MODEL（必要）與"
                   "CITECHECK_REVIEW_PROVIDER（選用），金鑰沿用 ANTHROPIC_API_KEY／OPENAI_API_KEY。未執行。", err=True)
        raise typer.Exit(2)
    if base.model == os.environ.get("CITECHECK_MODEL"):
        typer.echo("複核模型與產生爭點表的模型相同（CITECHECK_MODEL），等於自己檢查自己，未執行。", err=True)
        raise typer.Exit(2)
    con = connect(db)
    typer.echo(review_samples(con, CachingClient(base, base.model), out, n, seed))


if __name__ == "__main__":
    app()
