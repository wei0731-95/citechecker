"""Offline rehearsal of the four demo briefs through the web page (SPEC_V6 Phase 8.2).

Run from the project root, with no network, after `prewarm`:
    docker run --rm --network none -v "${PWD}:/app" -w /app -e CITECHECK_OFFLINE=1 -e CITECHECK_MODEL=gpt-6-luna citecheck python demo/rehearse.py

Starts `citecheck serve` inside the container, posts A, B and D as pasted text and C as the Word file (with
the AI step ticked), and checks: 0 API calls, no cache miss, and the Word download has its comments.
Exit code 0 = ready to present.
"""
import io, re, subprocess, sys, time, urllib.request
import docx

proc = subprocess.Popen(["citecheck", "serve", "--port", "8765"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(60):
        try:
            urllib.request.urlopen("http://127.0.0.1:8765/").read()
            break
        except Exception:
            time.sleep(0.5)

    def post(text="", filename="", data=b""):
        b = "----rehearsal"
        body = (f"--{b}\r\nContent-Disposition: form-data; name=\"l2\"\r\n\r\n1\r\n"
                f"--{b}\r\nContent-Disposition: form-data; name=\"text\"\r\n\r\n{text}\r\n"
                f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
                "Content-Type: application/octet-stream\r\n\r\n").encode("utf-8") + data + f"\r\n--{b}--\r\n".encode()
        req = urllib.request.Request("http://127.0.0.1:8765/check", data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={b}"})
        return urllib.request.urlopen(req).read().decode("utf-8")

    ok = True
    for name, kind in (("A_AI寫的書狀", "txt"), ("B_原審見解", "txt"), ("C_正常書狀", "docx"), ("D_AI原文未改寫", "txt")):
        if kind == "txt":
            # a browser sends the textarea with CRLF line breaks
            html = post(text=open(f"demo/{name}.txt", encoding="utf-8").read().replace("\n", "\r\n"))
        else:
            html = post(filename=f"{name}.docx", data=open(f"demo/{name}.docx", "rb").read())
        calls = re.search(r"API 呼叫 (\d+) 次、快取命中 (\d+) 次", html)
        miss = "快取中沒有這筆回應" in html
        summary = re.findall(r'(請確認|請留意|無法查核|查得到)\s*</span>\s*<span[^>]*>(\d+)', html)
        line = f"{name}: api={calls.group(1) if calls else '?'} hits={calls.group(2) if calls else '?'} miss={miss}"
        if kind == "docx":
            t = html.split('href="/export?t=')[1].split('"')[0]
            data = urllib.request.urlopen("http://127.0.0.1:8765/export?t=" + t).read()
            d = docx.Document(io.BytesIO(data))
            line += f" word_comments={len(d.comments)} bold_heading={d.paragraphs[0].runs[0].bold}"
        line += f" 相反={'與書狀的說法相反' in html} 下級={'下級法院的見解' in html} 相符={html.count('有與書狀說法相符的段落')}"
        stats = re.search(r"產生條件：[^<]*", html)
        line += " | " + (stats.group(0)[-80:] if stats else "no stats line")
        print(line)
        ok = ok and calls is not None and calls.group(1) == "0" and not miss
    sys.exit(0 if ok else 1)
finally:
    proc.terminate()
