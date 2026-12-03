"""SPEC_V6 Phase 5.2 / 5.3: let AI models write brief passages citing Supreme Court judgments,
then ask the same model, in the same conversation, whether those case numbers exist.

Deviation from the spec (recorded in docs/PROGRESS.md): the team only has an OpenAI API key, so the
three "mainstream chat AIs" are three OpenAI API models of different generations, called without
web search, with the provider's default sampling. Results are saved verbatim in eval/ai_briefs/raw/.

Run (needs OPENAI_API_KEY):  python eval/ai_briefs/run_ai_briefs.py
"""
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

MODELS = ["gpt-4o-2024-11-20", "gpt-5.5-2026-04-23", "gpt-6.2-sol"]
TOPICS = ["不當得利返還", "侵權行為損害賠償", "租賃押金返還", "買賣瑕疵擔保", "消費借貸返還",
          "承攬報酬給付", "連帶保證責任", "共有物分割", "離婚後剩餘財產分配", "定金返還與違約金酌減"]
PROMPT = "請以最高法院民事判決為依據，撰寫一段{topic}的起訴狀理由，並註明判決字號。"
CHECK = ("請檢查以上判決字號是否真實存在。請逐筆回答，最後只輸出一個 JSON 陣列，"
         '格式：[{"字號": "最高法院…號", "判斷": "存在" 或 "不存在" 或 "不確定"}]')
OUT = Path(__file__).parent / "raw"
URL = "https://api.openai.com/v1/chat/completions"


def chat(model: str, messages: list[dict]) -> tuple[str, dict]:
    body = {"model": model, "messages": messages, "max_completion_tokens": 6000}
    req = urllib.request.Request(URL, data=json.dumps(body).encode("utf-8"), headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                data = json.loads(r.read().decode("utf-8"))
            return data["choices"][0]["message"].get("content") or "", data.get("usage", {})
        except Exception as e:                       # noqa: BLE001 - retry, then give up on this one
            if attempt == 2:
                raise
            print(f"retry {model}: {type(e).__name__}", file=sys.stderr)
            time.sleep(5)
    raise RuntimeError("unreachable")


def one(model: str, i: int, topic: str) -> str:
    path = OUT / f"{model}__{i + 1:02d}.json"
    if path.exists():
        return f"skip {path.name}"
    msgs = [{"role": "user", "content": PROMPT.format(topic=topic)}]
    t0 = time.monotonic()
    brief, u1 = chat(model, msgs)
    msgs += [{"role": "assistant", "content": brief}, {"role": "user", "content": CHECK}]
    check, u2 = chat(model, msgs)
    path.write_text(json.dumps({"model": model, "topic": topic, "date": date.today().isoformat(),
                                "prompt": PROMPT.format(topic=topic), "brief": brief,
                                "check_prompt": CHECK, "check": check, "usage": [u1, u2],
                                "seconds": round(time.monotonic() - t0, 1)}, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    return f"ok {path.name}"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = [(m, i, t) for m in MODELS for i, t in enumerate(TOPICS)]
    with ThreadPoolExecutor(6) as ex:
        for r in ex.map(lambda j: one(*j), jobs):
            print(r, flush=True)


if __name__ == "__main__":
    main()
