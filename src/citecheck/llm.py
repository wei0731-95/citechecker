"""LLM access (SPEC 7.4). Model and key come only from environment variables."""
import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Protocol

DEFAULT_CACHE_DIR = Path("data/llm_cache")


class LLMConfigError(RuntimeError):
    pass


class LLMCallError(RuntimeError):
    """One call failed after retries (network, timeout, rate limit, server error) or, in offline mode,
    the answer is not in the cache. The caller degrades that one item instead of failing the check."""


OFFLINE_ENV = "CITECHECK_OFFLINE"


def offline() -> bool:
    return os.environ.get(OFFLINE_ENV, "").strip() == "1"


class OfflineClient:
    """Demo mode (SPEC_V6 Phase 2.2): never reaches the network. Wrapped by CachingClient, so cached
    answers are served and every miss raises LLMCallError."""

    def __init__(self, model: str):
        self.model = model

    def complete(self, system: str, user: str, max_tokens: int = 600) -> str:
        raise LLMCallError("offline cache miss")


_ERR_LOCK = threading.Lock()


def _record_usage(client, usage, in_key: str, out_key: str) -> None:
    """Add one response's token usage to client.input_tokens / output_tokens (SPEC_V6 Phase 7.1)."""
    if usage is None:
        return
    get = usage.get if isinstance(usage, dict) else (lambda k, d=None: getattr(usage, k, d))
    with _ERR_LOCK:
        client.input_tokens = getattr(client, "input_tokens", 0) + int(get(in_key, 0) or 0)
        client.output_tokens = getattr(client, "output_tokens", 0) + int(get(out_key, 0) or 0)


def tokens_of(client) -> tuple[int, int]:
    """(input, output) tokens actually sent to an API; cache hits count 0."""
    inner = getattr(client, "inner", client)
    return getattr(inner, "input_tokens", 0), getattr(inner, "output_tokens", 0)


def note_error(client, exc: Exception) -> None:
    """Count a degraded call on the client (thread-safe). Only the exception class and an HTTP status
    are kept, never a response body (it could echo the brief)."""
    with _ERR_LOCK:
        client.llm_errors = getattr(client, "llm_errors", 0) + 1
        if not getattr(client, "llm_error_message", None):
            status = getattr(exc, "status", None) or getattr(exc, "status_code", None)
            msg = "離線模式：快取中沒有這筆回應" if "offline" in str(exc) else type(exc).__name__
            client.llm_error_message = f"{msg}（HTTP {status}）" if status else msg


class LLMClient(Protocol):
    def complete(self, system: str, user: str, max_tokens: int = 600) -> str: ...


class AnthropicClient:
    """temperature 0, max_tokens 600, 60 s timeout, 2 retries (SDK-level)."""

    def __init__(self, model: str, api_key: str):
        import anthropic
        self.model = model
        self._client = anthropic.Anthropic(api_key=api_key, timeout=60.0, max_retries=2)

    @classmethod
    def from_env(cls) -> "AnthropicClient":
        model = os.environ.get("CITECHECK_MODEL")
        key = os.environ.get("ANTHROPIC_API_KEY")
        missing = [n for n, v in (("CITECHECK_MODEL", model), ("ANTHROPIC_API_KEY", key)) if not v]
        if missing:
            raise LLMConfigError("未設定環境變數：" + "、".join(missing))
        return cls(model, key)

    def complete(self, system: str, user: str, max_tokens: int = 600) -> str:
        import anthropic
        try:
            msg = self._client.messages.create(
                model=self.model, max_tokens=max_tokens, temperature=0, system=system,
                messages=[{"role": "user", "content": user}])
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError) as e:
            raise LLMConfigError(f"Anthropic API 回應 {getattr(e, 'status_code', '')}") from e
        except anthropic.APIError as e:
            err = LLMCallError(f"Anthropic API 呼叫失敗：{type(e).__name__}")
            err.status = getattr(e, "status_code", None)
            raise err from e
        _record_usage(self, getattr(msg, "usage", None), "input_tokens", "output_tokens")
        return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")


class MockClient:
    """Returns fixed responses (a str, or a list consumed in order; the last one repeats)."""

    def __init__(self, responses: str | list[str]):
        self.responses = [responses] if isinstance(responses, str) else list(responses)
        self.calls: list[tuple[str, str]] = []
        self.max_tokens: list[int] = []
        self.cache_hits = 0

    @property
    def api_calls(self) -> int:
        return len(self.calls)

    def complete(self, system: str, user: str, max_tokens: int = 600) -> str:
        self.calls.append((system, user))
        self.max_tokens.append(max_tokens)
        i = min(len(self.calls) - 1, len(self.responses) - 1)
        return self.responses[i]


class CachingClient:
    """Disk cache keyed by SHA-256 of (model, system, user); a hit never calls the inner client.

    max_tokens is not part of the key. api_calls / cache_hits are thread-safe counters.
    """

    def __init__(self, inner: LLMClient, model: str, cache_dir: Path | None = None):
        self.inner, self.model = inner, model
        self.dir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
        self.api_calls = 0
        self.cache_hits = 0
        self._lock = threading.Lock()

    def _path(self, system: str, user: str) -> Path:
        h = hashlib.sha256("\x00".join((self.model, system, user)).encode("utf-8")).hexdigest()
        return self.dir / f"{h}.txt"

    def complete(self, system: str, user: str, max_tokens: int = 600) -> str:
        p = self._path(system, user)
        if p.exists():
            with self._lock:
                self.cache_hits += 1
            return p.read_text(encoding="utf-8")
        if isinstance(self.inner, OfflineClient):            # demo mode: a miss is not an API call
            raise LLMCallError("offline cache miss")
        with self._lock:
            self.api_calls += 1
        out = self.inner.complete(system, user, max_tokens=max_tokens)
        self.dir.mkdir(parents=True, exist_ok=True)
        p.write_text(out, encoding="utf-8")
        return out

    def forget(self, system: str, user: str) -> None:
        """Drop a cached response (used when it failed to parse, so a retry reaches the API)."""
        self._path(system, user).unlink(missing_ok=True)


class OpenAIClient:
    """OpenAI Chat Completions over plain HTTPS (stdlib only; no extra dependency).

    Mirrors AnthropicClient: temperature 0, 600 output tokens, 60 s timeout, 2 retries.
    To keep reasoning models from spending the 600-token budget on thinking, reasoning_effort is
    sent (default "low"; CITECHECK_REASONING_EFFORT overrides, "off" omits it).
    If the API rejects temperature or reasoning_effort for the chosen model, that parameter is
    dropped, a warning is printed and the call is repeated (deviation from the fixed settings).
    """

    URL = "https://api.openai.com/v1/chat/completions"

    def __init__(self, model: str, api_key: str, url: str | None = None):
        self.model, self._key, self._url = model, api_key, url or self.URL
        effort = os.environ.get("CITECHECK_REASONING_EFFORT", "low").strip().lower()
        self._optional: dict = {"temperature": 0}
        if effort and effort != "off":
            self._optional["reasoning_effort"] = effort

    @classmethod
    def from_env(cls) -> "OpenAIClient":
        model = os.environ.get("CITECHECK_MODEL")
        key = os.environ.get("OPENAI_API_KEY")
        missing = [n for n, v in (("CITECHECK_MODEL", model), ("OPENAI_API_KEY", key)) if not v]
        if missing:
            raise LLMConfigError("未設定環境變數：" + "、".join(missing))
        # CITECHECK_OPENAI_BASE_URL: full chat-completions URL of an OpenAI-compatible server (e.g. a local Ollama)
        return cls(model, key, os.environ.get("CITECHECK_OPENAI_BASE_URL") or None)

    def _post(self, system: str, user: str, max_tokens: int = 600, optional: dict | None = None) -> str:
        import json
        import urllib.error
        import urllib.request

        body = {"model": self.model, "max_completion_tokens": max_tokens,
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user}]}
        body.update(dict(self._optional) if optional is None else optional)
        req = urllib.request.Request(
            self._url, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._key}"})
        with urllib.request.urlopen(req, timeout=int(os.environ.get("CITECHECK_TIMEOUT", "60"))) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        _record_usage(self, data.get("usage"), "prompt_tokens", "completion_tokens")
        choice = data["choices"][0]
        content = choice["message"].get("content") or ""
        if not content:
            import sys
            u = data.get("usage", {}).get("completion_tokens_details", {}) or {}
            print(f"警告：模型回傳空內容（finish_reason={choice.get('finish_reason')}，"
                  f"reasoning_tokens={u.get('reasoning_tokens')}）。若為 length，代表 600 token 上限"
                  "被思考過程用完。", file=sys.stderr)
        return content

    def complete(self, system: str, user: str, max_tokens: int = 600) -> str:
        import sys
        import time
        import urllib.error

        last: Exception | None = None
        for attempt in range(3):  # first try + 2 retries
            sent = dict(self._optional)   # a snapshot: parallel calls may drop a setting meanwhile
            try:
                return self._post(system, user, max_tokens, sent)
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")
                rejected = [k for k in sent if k in detail]
                if e.code == 400 and rejected:
                    for k in rejected:
                        if self._optional.pop(k, None) is not None:   # warn once, even with parallel calls
                            print(f"警告：此模型不接受 {k}，已省略該參數重試。", file=sys.stderr)
                    continue
                if e.code in (401, 403, 404):
                    raise LLMConfigError(f"OpenAI API 回應 {e.code}：{detail[:200]}") from e
                if e.code == 400:
                    raise LLMConfigError(f"OpenAI API 拒絕請求：{detail[:200]}") from e
                last = e
            except (urllib.error.URLError, TimeoutError) as e:
                last = e
            time.sleep(2 ** attempt)
        err = LLMCallError(f"OpenAI API 呼叫失敗：{type(last).__name__}")
        err.status = getattr(last, "code", None)
        raise err


def client_from_env():
    """CITECHECK_PROVIDER = anthropic (default) | openai. With CITECHECK_OFFLINE=1 no key is needed and
    nothing is sent anywhere: only CITECHECK_MODEL (part of the cache key) must be set."""
    if offline():
        model = os.environ.get("CITECHECK_MODEL")
        if not model:
            raise LLMConfigError("未設定環境變數：CITECHECK_MODEL（離線模式也需要，因為它是快取的一部分）")
        return OfflineClient(model)
    provider = os.environ.get("CITECHECK_PROVIDER", "anthropic").strip().lower()
    if provider == "openai":
        return OpenAIClient.from_env()
    if provider == "anthropic":
        return AnthropicClient.from_env()
    raise LLMConfigError(f"CITECHECK_PROVIDER 只能是 anthropic 或 openai，目前為：{provider}")


def review_client_from_env():
    """The reviewer for issues-review: CITECHECK_REVIEW_MODEL (required, must differ from the table's model) and
    CITECHECK_REVIEW_PROVIDER (default: CITECHECK_PROVIDER). Keys come from the same variables as client_from_env."""
    model = os.environ.get("CITECHECK_REVIEW_MODEL")
    provider = (os.environ.get("CITECHECK_REVIEW_PROVIDER") or os.environ.get("CITECHECK_PROVIDER", "anthropic")).strip().lower()
    key_name = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}.get(provider)
    if key_name is None:
        raise LLMConfigError(f"CITECHECK_REVIEW_PROVIDER 只能是 anthropic 或 openai，目前為：{provider}")
    key = os.environ.get(key_name)
    missing = [n for n, v in (("CITECHECK_REVIEW_MODEL", model), (key_name, key)) if not v]
    if missing:
        raise LLMConfigError("未設定環境變數：" + "、".join(missing))
    if provider == "openai":
        return OpenAIClient(model, key, os.environ.get("CITECHECK_OPENAI_BASE_URL") or None)
    return AnthropicClient(model, key)


def type_only(error: str) -> str:
    """'JSONDecodeError: Expecting value: line 1…' -> text before the first colon, at most 60 chars.

    Parse errors can quote the model output, so the details after the colon are dropped."""
    return error.split(":", 1)[0].split("：", 1)[0][:60]


DEBUG_LOG_ENV = "CITECHECK_DEBUG_LOG"
SERVE_MODE = False          # set by `citecheck serve`: model output is never logged from the web page


def log_failure(error: str, raw: str) -> None:
    """Record that a model answer could not be used (path: env CITECHECK_FAILURE_LOG).

    SPEC_V6 6.4: only the error type and the length of the output. The output itself (it can echo
    the brief) only with CITECHECK_DEBUG_LOG=1, and never under `citecheck serve`.
    """
    path = os.environ.get("CITECHECK_FAILURE_LOG", "data/llm_failures.log")
    entry = {"error": type_only(error), "raw_chars": len(raw or "")}
    if os.environ.get(DEBUG_LOG_ENV) == "1" and not SERVE_MODE:
        entry["error"], entry["raw"] = error[:300], (raw or "")[:3000]
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass
