# 決賽展示：離線模式

現場網路不可靠，所以展示用「離線模式」：事先把 AI 的回應存進快取，現場只讀快取、完全不連網。

## 展示前（有網路、有 API 金鑰時做一次）

```powershell
docker run --rm -e CITECHECK_PROVIDER -e CITECHECK_MODEL -e OPENAI_API_KEY -v "${PWD}:/app" -w /app citecheck citecheck prewarm demo/A_AI寫的書狀.txt demo/B_原審見解.txt demo/C_正常書狀.txt
```

再執行一次，最後一行必須是「合計 API 呼叫 0 次、失敗 0 次。快取已完整，可以離線展示。」

## 現場（不需要網路、不需要金鑰）

```powershell
docker run --rm -p 127.0.0.1:8000:8000 -e CITECHECK_OFFLINE=1 -e CITECHECK_MODEL=gpt-6-luna -v "${PWD}:/app" -w /app citecheck citecheck serve --host 0.0.0.0 --port 8000
```

- `CITECHECK_MODEL` 必須和 prewarm 時相同（它是快取的一部分）。
- 貼上的文字必須和 prewarm 的檔案**一字不差**；改一個字就會變成快取未命中，該筆引用會標成「不確定」，報告頂端會說明「離線模式：快取中沒有這筆回應」。查得到、查不到這類不需要 AI 的結果不受影響。
- 彩排時拔掉網路線（或關 Wi-Fi）跑一次完整流程。

## 驗收紀錄
- 2026-12-03：`samples/01`–`05` 先 prewarm 兩次（第二次 0 次 API 呼叫），再以 `docker run --network none -e CITECHECK_OFFLINE=1` 查核，五份的每筆結果與連網時相同。
