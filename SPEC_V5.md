# citecheck 修正規格（SPEC_V5）：切段修正、爭點整理容錯、判決頁改善

> **使用方式**：對實作的模型說「讀 SPEC_V5.md，依序做 Phase S、Phase J、Phase U、Phase R、Phase M，一次只做一個 Phase」。
> 這份文件是寫給**沒有看過這個專案的模型**，所以第 0、1 節先說明架構與工作規則。請先讀完第 0–2 節，再開始做 Phase S。
> 本文件與 SPEC_V2／V3／V4 衝突時，以本文件為準。

---

## 0. 專案是什麼、架構長怎樣

### 0.1 用途
`citecheck` 是本機執行的書狀引用查核工具（Python 3.11、Docker）。它有兩個功能：
1. **書狀查核**：使用者貼上書狀，工具找出其中引用的法條與最高法院民事裁判，檢查是否查得到（L1），並可選擇用 AI 比對書狀說法與原文是否相符（L2）。
2. **裁判的各方主張整理**（SPEC_V4）：打開一件最高法院民事判決，看到上訴人、被上訴人、原審、最高法院在各爭點上的立場對照表。

資料來源：全國法規資料庫（法規）、司法院開放資料（3,030 份最高法院民事裁判，其中判決 433 份），全部存在 SQLite（`data/citecheck.db`）。

### 0.2 模組地圖（`src/citecheck/`）

| 模組 | 做什麼 |
|---|---|
| `db.py` | `connect()`、`SCHEMA`（所有資料表）、`SCHEMA_VERSION` |
| `ingest_laws.py`、`ingest_judgments.py` | 匯入原始資料 |
| `normalize.py` | 正規化文字（全形→半形、中文數字→阿拉伯數字等），並保留與原文的位移對照 |
| `extract.py` | 從書狀抽出法條、裁判字號、其他依據、未辨識的引用句、主張句 |
| `verify.py` | L1：查表確認法條與字號是否存在 |
| `statute_check.py` | 法條的項款檢查（B1）與法條內容比對（B2，用 AI） |
| **`segment.py`** | **規則切段**：把一份裁判切成 header／主文／理由／footer，理由欄每段標一個角色（`SegmentRole`：`PARTY_CLAIM` 當事人、`LOWER_COURT` 原審、`SUPREME_COURT` 本院、`MAIN_TEXT`、`UNKNOWN`）。版本常數 `SEGMENT_RULES_VERSION` |
| `index.py` | `build-index`：把所有裁判切段後存進 `segments`、`passages`、`passages_fts`。切段版本改變時會清空並重建所有衍生資料表 |
| `retrieve.py` | 在一件裁判內用 BM25 找與主張句最相關的段落 |
| `prep.py` | 第一次用到某件裁判時，用 AI 標出本院段落中「轉述別人說法」的句子，存進 `quoted_sentences`／`judgment_prep` |
| `judge.py` | L2 判決內容比對（提示詞、判斷規則、平行呼叫與上限 `run_limited`、`_log_failure`） |
| `suggest.py` | 找出論述相近的裁判 |
| `report.py` | 查核主流程 `build_report()` 與 HTML 報告 `render_html()` |
| **`sides.py`** | **SPEC_V4 P**：把理由欄每段的角色細分成說話者 `Speaker`（上訴人、被上訴人、當事人〔無法判別〕、原審、本院…），完全依賴 `segment.py` 的角色 |
| **`issues.py`** | **SPEC_V4 I**：把一件判決交給 AI 整理成爭點對照表，驗證後存進 `judgment_issues` |
| `lookup.py` | 由字號或 JID 找裁判 |
| **`judgment_view.py`** | **SPEC_V4 W**：判決頁要顯示的資料 |
| **`server.py`** | 本機網頁：`GET /`、`POST /check`、`GET /judgment`、`POST /judgment/issues` |
| `llm.py` | AI 用戶端（Anthropic、OpenAI、`MockClient`、硬碟快取 `CachingClient`）、`client_from_env()` |
| `evaluate.py` | 評測指標 |
| `cli.py` | 指令：`ingest-laws`、`ingest-judgments`、`build-index`、`stats`、`check`、`eval`、`eval-retrieval`、`eval-suggest`、`serve`、`prep-samples`、`issues`、`issues-samples` |
| `models.py` | 所有 pydantic 模型與 Enum |
| `templates/` | `form.html.j2`（首頁）、`report.html.j2`（查核報告）、`judgment.html.j2`（判決頁） |

### 0.3 資料流
```
裁判原文 ──segment.py──> segments（每段一個角色）──index.py──> passages、passages_fts
                                   │
               ┌───────────────────┼─────────────────────────┐
               ▼                   ▼                         ▼
        judge.py（L2 比對）   prep.py（轉述句）        sides.py（說話者）
               │                                             ▼
               ▼                                     issues.py（AI 爭點表）
        report.py ─> 查核報告                                 ▼
                                                   judgment_view.py ─> 判決頁
```
**重點：`segment.py` 的角色是兩個功能共同的地基。** 角色標錯，L2 可能把當事人的話當成最高法院見解（最不能犯的錯：錯誤的綠色），爭點整理的驗證也會把正確的 AI 輸出擋掉。

### 0.4 衍生資料與何時失效

| 資料表 | 產生者 | 何時重做 |
|---|---|---|
| `segments`、`passages`、`passages_fts` | `build-index` | `SEGMENT_RULES_VERSION` 改變時，`build-index` 自動清空重建 |
| `quoted_sentences`、`judgment_prep` | `prep.py`（AI） | 切段版本變了被清空；或提示詞版本、模型不同時重做 |
| `judgment_issues` | `issues.py`（AI） | 切段版本變了被清空；或提示詞版本、模型不同時重做；狀態 `failed` 下次會重試 |
| `data/llm_cache/` | `CachingClient` | 以（模型、系統提示、使用者提示）的雜湊為鍵，內容相同就不再呼叫 API |

---

## 1. 工作規則（摘自 SPEC_V2 §1，必須遵守）

1. **不要猜**：本文件給了逐字文字、清單、程式碼的地方，照抄。沒寫到而必須決定的地方，選最保守的做法，並寫進 PROGRESS.md 的「我做的解讀」。**不得為了讓測試通過或數字好看而放寬規則。**
2. **執行環境**：一律在 Docker 裡跑（映像檔 `citecheck`）。本機的 Python 不要用。在專案根目錄用 PowerShell：
   - 跑測試：`docker run --rm -v "${PWD}:/app" -w /app citecheck pytest -q`
   - 跑指令：`docker run --rm -v "${PWD}:/app" -w /app citecheck citecheck <子指令>`
   - 需要 API 的指令再加：`-e CITECHECK_PROVIDER -e CITECHECK_MODEL -e OPENAI_API_KEY -e ANTHROPIC_API_KEY -e CITECHECK_REASONING_EFFORT`
3. **不得新增相依套件**，只能用標準函式庫與 `pyproject.toml` 已列的套件。程式不得連網，唯一的對外連線是 `llm.py` 呼叫 AI。
4. **測試**：修正既有行為之前先寫一個會失敗的測試。測試不得呼叫真實 API（用 `MockClient`），不得讀寫 `data/citecheck.db`（用 `tmp_path`）。假資料檔名加 `fake_`。因規則改變而調整預期值的既有測試，要在 PROGRESS.md 逐一列出「哪個測試、原預期、新預期、對應本文件哪一項」。
5. **AI 標註**：所有評測數字後面加「（AI 標註，未經人工複核）」。不得因為系統輸出與金標不同就改金標。
6. **版本控制**：每個 Phase 結束 commit 一次，訊息用英文，只 commit 自己改的檔案，不要 push。
7. **必須停下來回報的情況（只有這些）**：
   - 任何一個 Phase 結束（寫完 PROGRESS.md 並 commit 之後）。
   - 遇到 `database is locked`、檔案被占用、磁碟空間不足（不要重試到成功）。
   - 需要真實 API 但環境變數沒設定：把不需要 API 的部分做完，寫明哪些步驟「未執行」，不得用假資料代替。
   - 本文件寫明「停下來」的驗收條件不符合。
8. **每個 Phase 結束時**，在 `docs/PROGRESS.md` 最後新增一節，標題 `## SPEC_V5 Phase X`，依序寫：完成了什麼、我做的解讀、被調整預期值的既有測試、pytest 通過項數、評測數字（之前 → 之後）、沒做或沒驗證的事。

---

## 2. 為什麼要改（2026-11-18 檢查結果）

SPEC_V4 的 Phase IV 用 gpt-6-luna 抽樣 20 份判決整理爭點：成功 17、失敗 3，忠實率 0.909（門檻 0.90，只多 1 格）。檢查後發現：

1. **3 份失敗全部是規則切段把說話者標錯**，AI 的輸出其實是對的：
   - `TPSV,112,台上,7`：「本院之判斷」底下的「(三)被上訴人主張…，除違反上開規定…外，並有不備理由之違法」是最高法院複述後評價，卻被標成被上訴人；下一段「(四)本件相關事實尚非明確，本院無從為法律上判斷」也跟著被標成被上訴人。
   - `TPSV,114,台上,1071`：「㈡主張不當得利請求權存在之當事人，…應負舉證責任」是最高法院的法律見解，因為通用的當事人陳述規則看到開頭的「主張」就判成當事人。
   - `TPSV,112,台上,113`：「一、本件原審…等詞，為其判斷之基礎」因為開頭多了「本件」，沒被認成原審，標成 `UNKNOWN`。
2. **同類錯誤很普遍**：433 份判決中，「上訴論旨／上訴意旨」開頭的段落有 51 段，全部出現在最高法院段落之後，其中 50 段含「非無理由／非有理由／求予廢棄」等結論語，剩下 1 段是「自為判決」。也就是說，這些都是最高法院的收尾段，卻被標成上訴人。「本院之判斷」標題之後還有 15 段當事人標記的段落，逐段看過，全部是最高法院在複述後評價。
3. **驗證太嚴**：只要一個爭點不合格，整份結果就作廢。
4. **判決頁的缺口**：首頁沒有「輸入字號查看判決」的輸入框（SPEC_V4 漏寫）；失敗後沒有重試按鈕；換了模型後頁面仍顯示舊結果卻沒有提示；兩人同時按同一份的整理按鈕會重複呼叫 AI。
5. **SPEC_V4 §0 的一個數字錯了**：「每份判決判別出的當事人方數」當初的量測腳本把「上訴意旨」當成另一方。正確數字是 0 方 27、1 方 87、2 方 319。

---

## 3. Phase S — 切段規則第 3 版（`segment.py`）

做的順序：S1 → S2 → S3 → S4 → 測試 → 重建索引 → 量測 → 文件。

### S1. 「本件原審」是原審標記（只用在判決）
在 `LOWER_MARKERS` 下面新增常數：
```python
# SPEC_V5 S1: 判決中以「本件原審…」開頭的段落（只用在判決；裁定中這樣用會讓後面本院的段落被沿用成原審）
LOWER_MARKERS_CASE = ["本件原審", "本件原法院", "本件原判決", "本件第一審"]
```
`role_of` 改為 `role_of(paragraph: str, judgment: bool = False)`。檢查原審標記時，`judgment` 為 True 才把 `LOWER_MARKERS_CASE` 加進去：
```python
    for markers, role in ((PARTY_MARKERS, SegmentRole.PARTY_CLAIM),
                          (LOWER_MARKERS + (LOWER_MARKERS_CASE if judgment else []), SegmentRole.LOWER_COURT),
                          (SUPREME_MARKERS, SegmentRole.SUPREME_COURT)):
```
`_backfill_lower`（SPEC_V3 H1 規則三）裡的 `reason[k].marker in LOWER_MARKERS` 改為 `reason[k].marker in LOWER_MARKERS + LOWER_MARKERS_CASE`。

### S2. 通用當事人陳述句：關鍵字前面至少要有一個字
`_PARTY_CLAUSE` 的 `{0,40}` 改為 `{1,40}`：
```python
_PARTY_CLAUSE = re.compile(r"^[^，。：；]{1,40}?(?:主張|則以|辯稱|抗辯|陳稱|略以)")
```
（依據：段落直接以「主張」等字開頭時沒有主詞，不是當事人陳述。例如「主張不當得利請求權存在之當事人，…應負舉證責任」。）

### S3、S4. 判決中被誤標為當事人的最高法院段落
新增常數：
```python
# SPEC_V5 S3: 判決中，最高法院段落之後的「上訴論旨／上訴意旨」段落是本院的收尾（433 份判決中 51 段全部如此）
COURT_RECAP_MARKERS = ("上訴論旨", "上訴意旨")
```
`segment()` 中，從 `first_reason = len(segs)` 這一行起，到 `_backfill_lower(segs[first_reason:])` 這一行為止（目前約第 174–182 行），**整段**換成下面的程式。上面的 `first_line`、`state` 兩行不動；H1 規則一、二、三的行為不變：
```python
    is_ruling = "裁定" in first_line
    seen_supreme = seen_heading = False                          # SPEC_V5 S3, S4
    first_reason = len(segs)
    for p in _split_lower_end(_reflow(reason)):                  # H1 rule 1
        role, marker = role_of(p, judgment=not is_ruling)        # SPEC_V5 S1
        if role == SegmentRole.PARTY_CLAIM and not is_ruling and (
                (seen_supreme and marker in COURT_RECAP_MARKERS)  # S3
                or seen_heading):                                 # S4
            role = SegmentRole.SUPREME_COURT
        if role is not None:
            state = role
        if state == SegmentRole.SUPREME_COURT:
            seen_supreme = True
        if marker == "本院":
            seen_heading = True
        add(state, p, "reason", marker)
        if _ends_lower(p):                                       # H1 rule 2
            state = SegmentRole.SUPREME_COURT
    _backfill_lower(segs[first_reason:])                         # H1 rule 3
```
說明：
- S3：判決中，在任何一段本院段落之後，以「上訴論旨／上訴意旨」開頭的段落 → 本院。
- S4：判決中，在「本院之判斷」這類以「本院」開頭的段落之後，所有原本會被標成當事人的段落 → 本院。
- 改的是 `role`，所以後面沒有標記詞、沿用前一段角色的段落，也會一起變成本院。`marker` 欄位不改。
- 這些段落裡常有最高法院複述當事人說法的句子。這由既有的轉述句整理（`prep.py`）標出來，L2 比對時會拆出去。這是原本就有的設計，不要另外處理。

### S5. 其他
- `SEGMENT_RULES_VERSION` 改為 `3`。
- `docs/SEGMENT_RULES.md` 新增第 8 節，說明 S1–S4 與第 2 節、S7 的數字。
- 重新產生樣本：`python -m citecheck.segment` 與 `python -m citecheck.segment --ruling`（覆寫 `docs/segment_samples/`、`docs/segment_samples_ruling/`；不在新摘要裡的舊樣本檔要刪除）。
- 修正 `SPEC_V4.md` §0 這一句：把「2 方 286 份、3 方以上 39 份、1 方 81 份、0 方 27 份」改為「2 方 319 份、1 方 87 份、0 方 27 份（2026-11-18 更正：原數字的量測腳本把『上訴意旨』當成另一方）」。

### S6. 測試（`tests/test_segment.py`，用測試內的假判決全文，每個都要有「主文」「理由」標題）
1. 判決：`一、本件原審以：甲等詞，為其判斷之基礎。`／`二、按乙見解。` → 第 1 段 `LOWER_COURT`、marker 是 `本件原審`；第 2 段 `SUPREME_COURT`。
2. 裁定（首行「最高法院民事裁定」）：同樣兩段 → 兩段都是 `SUPREME_COURT`（S1 不作用於裁定）。
3. `role_of("主張不當得利之人，應負舉證責任。")` → `(None, None)`；`role_of("上訴人主張：甲。")` 仍是 `PARTY_CLAIM`。
4. 判決：`一、上訴人主張：甲。`／`二、原審以：乙等詞，為其判斷之基礎。`／`三、按丙見解。`／`四、上訴論旨，指摘原判決不當，求予廢棄，非無理由。` → 第 4 段 `SUPREME_COURT`、marker 仍是 `上訴論旨`。
5. 判決：`一、上訴意旨略以：原判決不當。`／`二、按甲見解。` → 第 1 段仍是 `PARTY_CLAIM`（前面沒有本院段落，S3 不作用）。
6. 判決：`一、上訴人主張：甲。`／`二、本院之判斷：`／`㈠按乙見解。`／`㈡被上訴人主張丙，惟查丁。`／`㈢本件事實尚非明確。` → 第 4、5 段都是 `SUPREME_COURT`（S4，第 5 段沿用）。
7. 裁定：`一、上訴論旨略以：原裁定不當。`／`二、本院按甲見解。`／`三、上訴人主張乙。` → 角色與 v2 相同（S3、S4 不作用於裁定）。
8. SPEC_V3 H1 的 5 個測試仍然通過。

預期會被調整預期值的既有測試（實際以跑出來的為準，全部列進 PROGRESS）：
- `test_segment.py::test_roles_with_state_carry_over_indented_style`：「㈡上訴論旨」由 `PARTY_CLAIM` 改為 `SUPREME_COURT`（S3／S4）。
- `test_segment.py::test_flush_left_style_splits_on_short_last_line`：第 3 段「二、上訴論旨…」由 `PARTY_CLAIM` 改為 `SUPREME_COURT`（S3）。

### S7. 重建與量測（驗收數字）
1. `citecheck build-index`。回報段落數、passages 數、全文索引段落數、耗時。
2. 對所有裁判比較 v2 與 v3 的角色（可以寫一支一次性的腳本：用 `git show HEAD:src/citecheck/segment.py` 取得 v2 的程式，兩邊都對 `judgments.full_text` 執行 `segment()`）。**實作正確時必須得到以下數字**（2026-11-18 用原型量測）：
   - 每份文件的段落數，v2 與 v3 完全相同。
   - 判決：角色改變 96 段，分布在 65 份判決；其中 `PARTY_CLAIM→SUPREME_COURT` 94 段、`UNKNOWN→LOWER_COURT` 2 段。
   - 裁定：角色改變 **0 段**。
   - 每條規則單獨套用時：S1 2 段（2 份）、S2 2 段（1 份）、S3 63 段（49 份）、S4 90 段（61 份）。
   - SPEC_V3 H1 的量測（原審理由範圍內角色卻不是 `LOWER_COURT` 的段數）仍為 **0**。
   - 三份失敗判決的說話者序列（`sides.numbered_reason`）：
     - `TPSV,112,台上,7,20260325,1`：其他、被上訴人、上訴人、原審×4、本院×6
     - `TPSV,112,台上,113,20230524,1`：原審、本院、本院
     - `TPSV,114,台上,1071,20260318,1`：上訴人、上訴人、原審、本院×5

   任何一個數字不符 → 停下來，列出差異，不要調整規則去湊數字。
3. 重跑 SPEC_V4 P4 的說話者量測（有標記的當事人段落、各方段數、`plaintiff_by_rule` 分布），回報之前 → 之後。
4. 重跑不需要 API 的評測，v1、v2 各一次，回報之前 → 之後：`eval --no-l2`、`eval-retrieval`、`eval-suggest`。

---

## 4. Phase J — 爭點整理的容錯（`issues.py`、`judgment_view.py`、模板）

### J1. 只丟掉不合格的爭點
把 `parse_issues` 的檢查分成兩層：

**整份作廢**（照舊 `raise ValueError`，觸發重試）：不是 JSON、pydantic 驗證失敗、`plaintiff` 不在列舉值內、`issues` 為 0 個或超過 6 個。

**只丟掉這個爭點**：SPEC_V4 I3 第 2–5 條，以及下面新增的 J2。把每個爭點的檢查抽成：
```python
def _issue_problem(n: int, it: _Issue, inp: IssuesInput) -> str | None:
    """None when issue n passes every per-issue rule; otherwise the reason (for the failure log)."""
```
不合格的爭點不放進結果，原因記進 `dropped`。全部爭點都不合格時 → `raise ValueError("no valid issue")`（整份作廢，觸發重試）。

`parse_issues` 回傳值新增一個鍵：`"dropped": [{"n": 原本的爭點序號, "reason": 原因}]`。有爭點被丟掉時，對每個被丟掉的爭點呼叫一次 `_log_failure(reason, raw)`（`call_issues` 裡已有 `raw`）。
`ensure_issues` 存進資料庫的結果新增 `"dropped_count": len(dropped)`。**提示詞與 `ISSUES_PROMPT_VERSION` 不變。**

### J2. 新增一條逐爭點規則
`supreme_court` 為 null 時，`favors` 必須是 `NONE`（本院沒有論述，就不可能有利於哪一方）。不符合 → 丟掉這個爭點。

### J3. 顯示
判決頁的爭點對照表下面，`dropped_count > 0` 時顯示（逐字）：`另有 {n} 個爭點的整理與原文對不上，沒有顯示。`
`issues-samples` 的 `_summary.md` 新增一行：`- 被丟掉的爭點：{總數} 個（{有丟掉爭點的份數} 份）`。

### J4. 測試（`tests/test_issues.py`）
1. 兩個爭點，第二個引用了錯誤說話者的段落 → 結果只有第一個爭點，`dropped` 有 1 筆，`ensure_issues` 回傳 `ok`、存入 `dropped_count=1`，AI 只呼叫 1 次。
2. 唯一的爭點不合格 → 整份作廢、重試；兩次都不合格 → `failed`。
3. J2：`supreme_court` 為 null、`favors` 為 `APPELLANT` → 這個爭點被丟掉。
4. 判決頁：`dropped_count=2` 時顯示 `另有 2 個爭點的整理與原文對不上，沒有顯示。`；為 0 時不顯示。
5. `test_each_validation_failure` 等既有測試：原本「整份失敗」的案例，若回應只有一個爭點，結果不變；預期值有變的列進 PROGRESS。

---

## 5. Phase U — 判決頁與首頁的改善（`server.py`、`judgment_view.py`、模板）

### U1. 首頁加上「查看一件判決」
`form.html.j2` 在 `</div>`（`.layout` 結束）之後、`</main>` 之前加上：
```html
<section class="lookup">
<h2>查看一件判決的各方主張整理</h2>
<form method="get" action="/judgment">
<label for="q">字號或 JID</label>
<input id="q" name="q" placeholder="例如：115年度台上字第114號">
<button type="submit">查看</button>
</form>
<p class="hint">只收錄最高法院民事裁判。查看本身不呼叫 AI；要整理爭點時，頁面上會另外詢問。</p>
</section>
```
- 不要用 `id="f"`、`id="go"`（那是書狀查核表單的按鈕腳本要找的）。首頁仍然只有那一段內嵌 JavaScript。
- 判決頁頂端（`回到書狀查核` 連結旁）也加一個同樣的查詢表單（可以精簡成一行：輸入框加按鈕），讓使用者能直接查下一件。
- 樣式沿用頁面既有的 CSS 變數，支援深色模式，手機寬度不可橫向捲動。

### U2. 整理失敗時可以重試
- `STATUS_MESSAGE["failed"]` 改為（逐字）：`這份裁判的爭點整理沒有成功。可以再試一次，或直接閱讀下方原文。`
- 狀態為 `failed` 時，訊息下面顯示與「用 AI 整理爭點」相同的 POST 表單，按鈕文字（逐字）：`再試一次（會再呼叫一次 AI 服務）`。
- 判決頁的內嵌腳本（停用按鈕）在顯示任何 POST 按鈕時都要存在。改寫模板最後的 `{% if %}` 條件即可，不要新增第二段腳本。
- 判決頁上一次最多只有一個 POST 表單：首次整理、U2 的重試、U3 的重新整理三者互斥。這個表單一律用 `id="f"`，按鈕一律用 `id="go"`，腳本才找得到；U1 的 GET 查詢表單不要用這兩個 id。
- `too_long` 不顯示按鈕（不變）。

### U3. 舊結果的提示
`build_view` 在狀態為 `ok` 時判斷結果是否「與目前設定不同」：
- 儲存的 `prompt_version` 不等於 `ISSUES_PROMPT_VERSION`，或
- 環境變數 `CITECHECK_MODEL` 有設定，且不等於儲存的 `model`。

符合時，在表格上方顯示（逐字，大括號換成實際值）：`這份整理是用 {model}（issues_prompt 第 {v} 版）產生的，與目前的設定不同。`，下面接一個 POST 表單，按鈕文字（逐字）：`用目前的設定重新整理（會呼叫 AI 服務）`。表格照常顯示。按下後 `ensure_issues` 會因為不可沿用而重做（既有行為）。

### U4. 同一件判決不要同時整理兩次
`server.py` 新增：
```python
_ISSUE_LOCKS: dict[str, threading.Lock] = {}
_ISSUE_LOCKS_GUARD = threading.Lock()

def _issue_lock(jid: str) -> threading.Lock:
    with _ISSUE_LOCKS_GUARD:
        return _ISSUE_LOCKS.setdefault(jid, threading.Lock())
```
`_judgment_issues` 在呼叫 `ensure_issues` 時持有該 jid 的鎖。第二個請求等第一個完成後，會因為已有可沿用的結果而不呼叫 AI。

### U5. 連線一定要關
`_judgment_issues` 改用 `try／finally` 關閉 SQLite 連線（現在是兩處各自 `con.close()`）。

### U6. 測試（`tests/test_judgment_page.py`、`tests/test_server.py`）
1. 首頁有 `action="/judgment"` 與 `name="q"` 的表單；首頁 `<script` 仍只出現 1 次；首頁仍不含字串 `checked`。
2. 判決頁有查詢表單。
3. `failed` 時有重試按鈕與新訊息，頁面有停用按鈕的腳本；`too_long` 時沒有按鈕。
4. U3：設定 `CITECHECK_MODEL=B`、儲存的模型是 `A` → 顯示提示與按鈕；相同時不顯示；`CITECHECK_MODEL` 沒設定時不顯示。
5. U4：用一個會 `time.sleep(0.3)` 再回應的假用戶端，兩個執行緒同時 POST 同一個 jid → AI 只被呼叫 1 次。
6. 所有新文字都經過跳脫。

---

## 6. Phase R — 小整理（不得改變任何行為）

1. 把 `judge._log_failure` 搬到 `llm.py`，改名為 `log_failure`（公開函式）。`judge.py`、`prep.py`、`statute_check.py`、`issues.py` 改為從 `llm` 匯入。`judge.py` 保留 `_log_failure = log_failure` 這一行別名，以免既有程式或測試失效。
2. 驗收：所有測試通過，**沒有任何既有測試的預期值需要調整**。需要調整就代表行為變了，要退回。

---

## 7. Phase M — 用真實 API 驗證（需要金鑰；沒有就停下）

使用模型 `gpt-6-luna`（與 SPEC_V2 C5、SPEC_V4 IV 相同，才能比較）。Phase S 已重建索引，所以所有轉述句整理與爭點整理都會重做。

1. **書狀查核的放行檢查**（切段改了，必須重做；這一項取代 SPEC_V3 的 V1）：`citecheck eval eval/testset_v2.jsonl --out eval/results_v5`。
   - 條件一：綠色精確率 ≥ 0.90。
   - 條件二：金標為 `PARTY_ARGUMENT` 或 `LOWER_COURT_VIEW` 而系統輸出 `COURT_HOLDING` 的題數 ≤ 1。
   - 與 `eval/results_api/` 逐題比較，列出判決標籤有變化的題目：題號、金標、之前、之後。
   - 特別檢查：S3、S4 讓 94 段變成本院，這些段落裡常有複述當事人說法的句子。若有任何題目因此變成錯誤的綠色，寫出被當成證據的段落、它的轉述句標註，以及原因。
   - 任一條件不符 → 停下來，依 SPEC_V2 §8 C5 的格式列出每一題答錯的綠色。
2. **爭點整理**：`citecheck issues-samples --n 20 --seed 42`（與 SPEC_V4 IV 相同的 20 份）。回報成功、失敗、`too_long` 的份數（之前：17／3／0），被丟掉的爭點數，API 呼叫次數與耗時。**特別回報**之前失敗的 3 份（112台上7、112台上113、114台上1071）現在的狀態。
3. **忠實率**：**一次只給一個子代理一格**（只給該格的摘要與它引用的原文段落），問（逐字）：`這句摘要是否忠實反映這些段落的內容？只回答 是 或 否，加一句理由。` 忠實率＝「是」的格數 ÷ 總格數。SPEC_V4 IV 是三個子代理各看 33 格，不符合規格，這次要照規格做。
4. **涵蓋率**：一次給一個子代理一件（主文與整份理由），問（逐字）：`這些爭點是否涵蓋了最高法院論述的主要問題？只回答 是 或 否，加一句理由。`
5. **驗收**：忠實率 ≥ 0.90、涵蓋率 ≥ 0.80、失敗份數 ≤ 3（不得比之前差）。任一項不符 → 列出每一個「否」與失敗的原因（從 `data/llm_failures.log` 看驗證錯誤），然後停下來。**不得修改提示詞、驗證規則或門檻。**
6. 所有數字後面加「（AI 標註，未經人工複核）」，寫進 PROGRESS.md 並 commit。

---

## 8. 不做的事
- 不改任何 AI 提示詞（`judge.py`、`prep.py`、`statute_check.py`、`issues.py`）與門檻。
- 不處理裁定的切段（S1、S3、S4 都明確排除裁定）。
- 不改書狀查核報告的顯示規則（SPEC_V2 §11）。
- 不擴充資料（SPEC_V2 Phase E 仍等資料）。

## 9. 已知風險
- S3、S4 讓 94 段變成本院。這些段落常是「最高法院複述當事人或原審說法，再加以評價」。L2 能不能正確處理，靠的是轉述句整理把複述的句子標出來；如果整理漏標，可能出現錯誤的綠色。Phase M 第 1 點就是為了檢查這件事。
- 爭點表的上訴人欄現在少了 51 段「上訴論旨」（原本被誤標為上訴人）。這些段落本來就是本院的結論，所以是更正，不是遺失。但某些判決的上訴人欄可能因此變成空白。
- 「本院」開頭的標題之後，S4 把所有當事人段落都視為本院。433 份判決中逐段看過的 15 段都正確，但資料擴充（Phase E）後要再抽查。
