"""Local web page (SPEC_V2 Phase D): paste a brief, get the same HTML report as `check`.

Standard library only (http.server). Nothing pasted is written to disk or logged.
"""
import secrets
import sys
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from jinja2 import Environment, PackageLoader, select_autoescape

from .db import DEFAULT_DB, connect
from .extract import build_lexicon
from .index import IndexNotReady
from .llm import CachingClient, LLMConfigError, client_from_env
from .judgment_view import (AI_NOTE, BUTTON_BUSY as ISSUES_BUSY, BUTTON_TEXT, EMPTY_CELL, SPEAKER_CLASS,
                            build_view)
from .issues import ISSUES_PROMPT_VERSION, ensure_issues
from .lookup import not_found_message, resolve
from .report import (DISCLAIMER, HEADER_STATEMENT, LEVEL_COLOR, LEVEL_HELP, LEVEL_LABEL, LEVEL_ORDER, PDF_LINK_TEXT,
                     SOURCES_LINE, build_report, render_html)
from .sides import SPEAKER_LABEL, Speaker

MAX_CHARS = 50_000
MAX_BODY = 600_000
MAX_MULTIPART = 6_000_000                  # SPEC_V6 6.1: a form carrying a .docx
MAX_FILE = 5 * 1024 * 1024
MSG_BAD_FILE = "只能上傳 Word 檔（.docx）。這個檔案無法以 Word 格式讀取。"
UPLOAD_LABEL = "或上傳 Word 檔（.docx，5 MB 以內）："
UPLOAD_HINT = "有上傳檔案時以檔案內容為準，不使用上方貼上的文字。檔案只在這台電腦的記憶體中處理，不會存檔。"
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MSG_TOO_LONG = "文字超過 50,000 字，請分段查核。"
MSG_EMPTY = "請貼上書狀文字。"
MSG_CHECK_FAILED = "查核時發生錯誤，請稍後再試。"
L2_LABEL = "同時比對內容是否相符（會把含有引用的句子傳送到外部 AI 服務，請先自行刪除姓名、身分證字號、地址等個人資料）"
BUTTON_BUSY = "查核中，內容比對可能需要一到兩分鐘，請不要關閉頁面"
ENV_HELP = ("需要設定的環境變數：CITECHECK_MODEL，以及 ANTHROPIC_API_KEY（CITECHECK_PROVIDER 未設定或為 anthropic）"
            "或 OPENAI_API_KEY（CITECHECK_PROVIDER=openai）")

# Usage hints on the form page (UI aid, SPEC_V3 Phase H; the fixed SPEC_V2 wording above is unchanged).
TEXT_HINT = ("可直接貼上從 Word 或 PDF 複製的文字，最多 50,000 字。查核在這台電腦上進行，"
             "貼上的文字不會存檔；沒有勾選下方選項時，不會傳送到任何外部服務。")
L2_HINT = "不勾選：只確認法條與字號查不查得到，幾秒內完成。勾選：再比對書狀說法與條文、裁判內容是否相符，需要先設定 AI 服務的金鑰。"
LEGEND_TITLE = "報告怎麼看"

_ENV = Environment(loader=PackageLoader("citecheck", "templates"), autoescape=select_autoescape(["html", "j2"]))


def render_form(text: str = "", error: str | None = None, l2: bool = False,
                lookup_q: str = "", lookup_error: str | None = None) -> bytes:
    """lookup_q / lookup_error: the judgment search box keeps what was typed and shows why nothing matched."""
    return _ENV.get_template("form.html.j2").render(
        text=text, error=error, l2=l2, header=HEADER_STATEMENT, l2_label=L2_LABEL, busy=BUTTON_BUSY,
        text_hint=TEXT_HINT, l2_hint=L2_HINT, legend_title=LEGEND_TITLE,
        upload_label=UPLOAD_LABEL, upload_hint=UPLOAD_HINT,
        legend=[(LEVEL_COLOR[k], LEVEL_LABEL[k], LEVEL_HELP[k]) for k in LEVEL_ORDER],
        lookup_q=lookup_q, lookup_error=lookup_error).encode("utf-8")


OTHER_LEGEND = "其他（例如程序事項）"
_LEGEND = [(SPEAKER_CLASS[sp], SPEAKER_LABEL[sp]) for sp in
           (Speaker.APPELLANT, Speaker.APPELLEE, Speaker.PARTY_UNKNOWN, Speaker.LOWER_COURT, Speaker.SUPREME_COURT)
           ] + [(SPEAKER_CLASS[Speaker.OTHER], OTHER_LEGEND)]          # docs/REVIEW_V5.md problem 5


def render_judgment(v: dict | None, choices=None, error: str | None = None) -> bytes:
    return _ENV.get_template("judgment.html.j2").render(
        v=v, choices=choices, error=error, header=HEADER_STATEMENT, ai_note=AI_NOTE, pdf_link=PDF_LINK_TEXT,
        no_index=IndexNotReady.MESSAGE, button_text=BUTTON_TEXT, busy=ISSUES_BUSY, empty_cell=EMPTY_CELL,
        prompt_version=ISSUES_PROMPT_VERSION, sources=SOURCES_LINE, disclaimer=DISCLAIMER,
        legend=_LEGEND).encode("utf-8")


class ExportStore:
    """Reports kept in memory (never on disk) so the page can offer the Word download (SPEC_V6 6.2)."""

    def __init__(self, size: int = 20, ttl: float = 3600):
        self.size, self.ttl = size, ttl
        self._items: OrderedDict[str, tuple[float, object, bytes | None]] = OrderedDict()
        self._lock = threading.Lock()

    def put(self, report, source: bytes | None) -> str:
        token = secrets.token_urlsafe(16)
        with self._lock:
            self._items[token] = (time.monotonic(), report, source)
            while len(self._items) > self.size:
                self._items.popitem(last=False)
        return token

    def get(self, token: str):
        with self._lock:
            item = self._items.get(token)
            if item is None or time.monotonic() - item[0] > self.ttl:
                self._items.pop(token, None)
                return None
            return item[1], item[2]


EXPORTS = ExportStore()


def parse_multipart(ctype: str, body: bytes) -> tuple[dict[str, str], tuple[str, bytes] | None]:
    """(text fields, (filename, bytes) of the first non-empty file field or None). In memory only."""
    from email.parser import BytesParser
    from email.policy import HTTP
    msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + ctype.encode("latin-1") + b"\r\n\r\n" + body)
    fields, upload = {}, None
    if not msg.is_multipart():
        return fields, None
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        filename = part.get_filename()
        data = part.get_payload(decode=True) or b""
        if filename is not None:
            if data and upload is None:
                upload = (filename, data)
        elif name:
            fields[name] = data.decode("utf-8", "replace")
    return fields, upload


_ISSUE_LOCKS: dict[str, threading.Lock] = {}
_ISSUE_LOCKS_GUARD = threading.Lock()


def _issue_lock(jid: str) -> threading.Lock:
    with _ISSUE_LOCKS_GUARD:
        return _ISSUE_LOCKS.setdefault(jid, threading.Lock())


class Handler(BaseHTTPRequestHandler):
    server_version = "citecheck"
    sys_version = ""
    db_path: Path = DEFAULT_DB
    aliases_path = Path("data/law_aliases.json")
    case_words_path = Path("data/case_words_tps_civil.json")

    # --- logging: time, method, path, status only; never the request content
    def log_message(self, format, *args):  # noqa: A002
        pass

    def log_request(self, code="-", size="-"):
        path = urlsplit(self.path).path
        print(f"{time.strftime('%H:%M:%S')} {self.command} {path} {code}", file=sys.stderr, flush=True)

    # --- helpers
    def _send(self, status: int, body: bytes = b"", ctype: str = "text/html; charset=utf-8",
              extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _plain(self, status: int, msg: str) -> None:
        self._send(status, msg.encode("utf-8"), "text/plain; charset=utf-8")

    def _port(self) -> int:
        return self.server.server_address[1]

    def _host_ok(self) -> bool:
        return self.headers.get("Host", "") in (f"127.0.0.1:{self._port()}", f"localhost:{self._port()}")

    # --- routing
    def do_GET(self):
        if not self._host_ok():
            return self._plain(403, "Forbidden")
        parts = urlsplit(self.path)
        if parts.path == "/judgment":
            return self._judgment_page((parse_qs(parts.query).get("q") or [""])[0])
        if parts.path == "/export":
            return self._export((parse_qs(parts.query).get("t") or [""])[0])
        if parts.path != "/":
            return self._plain(404, "Not Found")
        self._send(200, render_form())

    def _export(self, token: str):
        item = EXPORTS.get(token)
        if item is None:
            return self._plain(404, "這份報告已過期，請重新查核。")
        from .export_docx import build_docx
        report, source = item
        self._send(200, build_docx(report, source), DOCX_TYPE,
                   {"Content-Disposition": "attachment; filename=\"citecheck_report.docx\""})

    def _lexicon(self, con):
        return build_lexicon(con, self.aliases_path, self.case_words_path)

    def _judgment_page(self, q: str, error: str | None = None):
        """No AI call here. q is a case number or a JID."""
        con = connect(self.db_path)
        try:
            lex = self._lexicon(con)
            found = resolve(con, lex, q)
            if not found:                                        # docs/REVIEW_V5.md problem 1
                return self._send(200, render_form(lookup_q=q, lookup_error=not_found_message(con, lex, q)))
            if len(found) > 1:
                return self._send(200, render_judgment(None, choices=found))
            self._send(200, render_judgment(build_view(con, found[0]), error=error))
        finally:
            con.close()

    def _judgment_issues(self, jid: str):
        try:
            base = client_from_env()
        except LLMConfigError as e:
            return self._judgment_page(jid, f"{e}。{ENV_HELP}")
        con = connect(self.db_path)
        error = None
        try:
            with _issue_lock(jid):                                   # SPEC_V5 U4: one run per judgment at a time
                ensure_issues(con, jid, CachingClient(base, base.model))
        except Exception as e:                                       # a failed call must not crash the page
            error = f"呼叫 AI 服務失敗（{type(e).__name__}），請稍後再試。"
        finally:
            con.close()                                              # SPEC_V5 U5
        self._judgment_page(jid, error)

    def do_POST(self):
        if not self._host_ok():
            return self._plain(403, "Forbidden")
        path = urlsplit(self.path).path
        if path not in ("/check", "/judgment/issues"):
            return self._plain(404, "Not Found")
        origin = self.headers.get("Origin")
        if origin is not None and origin not in (f"http://127.0.0.1:{self._port()}", f"http://localhost:{self._port()}"):
            return self._plain(403, "Forbidden")
        length = self.headers.get("Content-Length")
        ctype = self.headers.get("Content-Type", "")
        multipart = path == "/check" and ctype.lower().startswith("multipart/form-data")
        limit = MAX_MULTIPART if multipart else MAX_BODY
        if length is None or not length.isdigit() or int(length) > limit:
            return self._plain(413, "Payload Too Large")        # body is not read
        body = self.rfile.read(int(length))
        source = None
        if multipart:
            fields, upload = parse_multipart(ctype, body)
            form = {k: [v] for k, v in fields.items()}
        else:
            form, upload = parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True), None
        if path == "/judgment/issues":
            return self._judgment_issues((form.get("jid") or [""])[0])
        text = (form.get("text") or [""])[0]
        want_l2 = "l2" in form
        if upload is not None:
            filename, data = upload
            if len(data) > MAX_FILE:
                return self._plain(413, "Payload Too Large")
            from .export_docx import docx_text
            try:
                if not filename.lower().endswith(".docx") or not data.startswith(b"PK"):
                    raise ValueError("not a docx")
                text, source = docx_text(data), data
            except Exception:                                   # any unreadable file: the same message
                return self._send(200, render_form(text, MSG_BAD_FILE, want_l2))
        if len(text) > MAX_CHARS:
            return self._send(200, render_form(text, MSG_TOO_LONG, want_l2))
        if not text.strip():
            return self._send(200, render_form("", MSG_EMPTY, want_l2))
        client = None
        if want_l2:
            try:
                base = client_from_env()
            except LLMConfigError as e:
                return self._send(200, render_form(text, f"{e}。{ENV_HELP}", want_l2))
            client = CachingClient(base, base.model)
        con = connect(self.db_path)                              # one connection per request
        try:
            lex = build_lexicon(con, self.aliases_path, self.case_words_path)
            report = build_report(text, "（上傳的 Word 檔）" if source else "（網頁貼上）", con, lex, client)
            jids = {j.jid for j in report.judgments if j.jid}
            link_jids = {r[0] for r in con.execute(
                f"SELECT jid FROM judgments WHERE doc_kind='判決' AND jid IN ({','.join('?' * len(jids))})",
                tuple(jids))} if jids else set()
        except IndexNotReady as e:
            return self._send(200, render_form(text, str(e), want_l2))
        except Exception as e:                                   # SPEC_V6 Phase 2.1: never a blank page
            print(f"{time.strftime('%H:%M:%S')} /check failed: {type(e).__name__}", file=sys.stderr, flush=True)
            return self._send(200, render_form(text, MSG_CHECK_FAILED, want_l2))
        finally:
            con.close()
        token = EXPORTS.put(report, source)
        self._send(200, render_html(report, back_link=True, judgment_link_jids=link_jids,
                                    export_link=f"/export?t={token}").encode("utf-8"))

    def _not_found(self):
        self._plain(404, "Not Found")

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _not_found


def make_server(host: str = "127.0.0.1", port: int = 8000, db: Path | str = DEFAULT_DB) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"db_path": Path(db)})
    return ThreadingHTTPServer((host, port), handler)


def serve(host: str = "127.0.0.1", port: int = 8000, db: Path | str = DEFAULT_DB) -> None:
    from . import llm
    llm.SERVE_MODE = True                      # SPEC_V6 6.4: CITECHECK_DEBUG_LOG has no effect here
    srv = make_server(host, port, db)
    print(f"http://127.0.0.1:{srv.server_address[1]}/  （按 Ctrl+C 結束）", file=sys.stderr, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
