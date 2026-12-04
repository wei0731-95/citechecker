# 資料更新流程（SPEC_V6 Phase 1.2、7.2）

本工具不寫爬蟲。裁判書包由使用者自己登入司法院資料開放平台下載；以下步驟把下載好的檔案匯入。

## 1. 下載哪些月份

- 來源：司法院資料開放平台（opendata.judicial.gov.tw）「裁判書」，每月一個 `.rar`，檔名如 `202601--(20261116Update).rar`。需要登入會員才能下載。
- 平台上最早的月份約為 1996 年（2026-12-03 在平台清單上看到共 370 個月份）。
- 涵蓋規則：案號年度 Y 要從西元 Y+1911 年 1 月到最新匯入的月份**每個月都有**，才算完整涵蓋（`verify.covered_years`）。缺一個月，該年度查不到的字號只會顯示「資料沒有涵蓋」。
- 目前（2026-12-04）已匯入 202209–202306、202401–202402、202405–202409、202411–202609，共 16,813 份；完整涵蓋 **114、115** 年度。
  - 要讓 113 年度完整涵蓋，還缺 **202403、202404、202410**。
  - 要讓 112 年度完整涵蓋，另外還缺 **202307–202312**。
  - 111 年度要從 202201 開始，目前從 202209 開始，所以不會完整涵蓋；但 2022-09 以後宣判的 110、111 年度字號已查得到。

## 2. 匯入步驟

以下在專案根目錄、Docker 中執行（Windows PowerShell）。把下載的 `.rar` 放在任一資料夾，例如 `C:\Users\<你>\Desktop\判決書`。

1. 先備份資料庫：
   ```powershell
   Copy-Item data\citecheck.db data\citecheck.backup.db
   ```
2. 只解出「最高法院民事」的檔案（Windows 內建的 `tar` 可以讀 rar；檔名是 Big5，要加 `hdrcharset=CP950`）：
   ```powershell
   $src = "C:\Users\<你>\Desktop\判決書"; $dst = "data\raw\judgments_v6"
   New-Item -ItemType Directory -Force $dst | Out-Null
   Get-ChildItem $src -Filter "*.rar" | Where-Object { $_.Name -match '^\d{6}--\(\d+Update\)\.rar$' } | ForEach-Object { tar --options "hdrcharset=CP950" -xf $_.FullName -C $dst "*TPSV,*" }
   ```
   檔名有「(1)」的是瀏覽器重複下載的副本，上面的條件會略過。
3. 匯入、建索引、看涵蓋範圍：
   ```powershell
   docker run --rm -v "${PWD}:/app" -w /app citecheck citecheck ingest-judgments data/raw/judgments_v6
   docker run --rm -v "${PWD}:/app" -w /app citecheck citecheck build-index
   docker run --rm -v "${PWD}:/app" -w /app citecheck citecheck stats
   ```
   `stats` 的「已涵蓋的案號年度」與「缺漏月份」要看一下。同一份裁判重複匯入會以後匯入的為準（`INSERT OR REPLACE`）。
4. 迴歸檢查（不需要 AI）：
   ```powershell
   docker run --rm -v "${PWD}:/app" -w /app citecheck citecheck eval eval/testset_v2.jsonl --out eval/results_update --no-l2
   ```
   L1 正確率應維持 100%。如果下降，看 `eval/results_update/errors.csv`。
5. **展示前一定要重新預熱 AI 快取**：資料增加會改變「相近裁判」的候選，舊快取可能缺回應（2026-12-04 實際發生在 demo A）。`citecheck prewarm demo/*.txt`，再跑 `demo/rehearse.py`（見 `demo/README.md`）。

## 3. 實測（2026-12-03，筆電、Docker Desktop）

| 項目 | 結果 |
|---|---|
| 每月壓縮檔大小 | 180–330 MB（202401–202609 共 30 個月，合計約 8 GB） |
| 每月最高法院民事 | 246–538 份 |
| 只解出最高法院民事（30 個月） | 16 秒，共 12,337 個檔案 |
| `ingest-judgments`（12,337 份） | 120 秒 |
| `build-index`（新建 9,816 份） | 41 秒 |
| 資料庫大小 | 79 MB → 274 MB（12,846 份裁判） |

2026-12-04 第二批（202209–202306，10 個月）：只解出最高法院民事 5 秒（4,476 份）、`ingest-judgments` 45 秒、`build-index` 42 秒（新建 3,967 份）；資料庫 274 MB → 356 MB。匯入時用另一個資料夾 `data/raw/judgments_2022`，只匯入新的月份。

每月例行更新只有一個月份（約 400 份），全部步驟約 1 分鐘（不含下載）。

## 4. 法規資料

法規來自全國法規資料庫的開放資料（`citecheck ingest-laws`，見 README）。法規資料超過 90 天沒有更新時，報告頁尾會提醒。建議與裁判一起每月更新。

## 5. 已刪除的裁判

平台另有「Delete-Infor 裁判書」清單（已從公開資料撤下的裁判）。目前**沒有**處理：已匯入後才被撤下的裁判仍會查得到。日後可依清單刪除對應的 JID。
