<p align="center">
  <img src="docs/images/banner.png" alt="CiteCheck 書狀引用查核器" width="100%">
</p>

<p align="center">
  <img alt="Python 3.11" src="https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white">
  <img alt="SQLite FTS5" src="https://img.shields.io/badge/SQLite-FTS5-003B57?logo=sqlite&logoColor=white">
  <img alt="LLM provider" src="https://img.shields.io/badge/LLM-OpenAI%20%7C%20Anthropic%20%7C%20Ollama-6E56CF">
  <a href="https://github.com/wei0731-95/citechecker/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/wei0731-95/citechecker/actions/workflows/tests.yml/badge.svg"></a>
  <img alt="License MIT" src="https://img.shields.io/badge/license-MIT-blue">
  <img alt="Not legal advice" src="https://img.shields.io/badge/not%20legal%20advice-%E2%9A%A0-lightgrey">
</p>

# CiteCheck — 書狀引用查核器

檢查書狀中引用的**法條**與**最高法院民事裁判**：在資料庫裡查不查得到，以及（選用）書狀的說法是不是最高法院自己的見解。也可以打開任一件最高法院民事判決，看上訴人、被上訴人、原審與最高法院各自的主張，以及本案結果。

> **本工具僅提供引用查核輔助，不構成法律意見，也不能取代律師。** 標示為綠色的引用仍請自行點連結核對原文。

**目錄**：[它能幫你抓到什麼](#它能幫你抓到什麼) · [報告畫面](#報告畫面) · [快速開始](#快速開始) · [判決的各方主張整理](#判決的各方主張整理) · [範本](#範本) · [架構](#架構) · [防誤判設計](#為什麼可以相信它的判斷防誤判設計) · [擴充與自訂](#擴充與自訂) · [開發](#開發)

---

## 報告畫面

查核報告把書狀原文中的每個引用依結果標上不同顏色，**顏色之外一律附文字標籤**（不只靠顏色辨識），並附原文連結與依據段落供自行核對。

**只查存在性（不需 AI）**：綠＝查得到、紅＝請確認、橘＝請留意、灰＝無法查核或僅確認字號。

![只查存在性的報告：原文依結果標色](docs/images/report-existence-check.png)

**含 AI 比對**：條文與書狀敘述對不上、判決段落其實是原審見解的標為橘色；與判決論述相反的標為紅色。

![含 AI 比對的報告：引用依比對結果標色](docs/images/report-ai-comparison.png)

**逐筆明細**：附裁判主文、書狀主張句，以及判決中最相關的原文段落（含段落角色與關係）。

![逐筆明細：與判決論述相反的引用](docs/images/report-detail.png)

---

# 第一部分：給使用者

## 它能幫你抓到什麼

| 問題 | 例子 | 需要 AI？ |
|---|---|---|
| 法規名稱或條號不存在 | 「民法第9999條」 | 不需要 |
| 引用已廢止的法規 | 「動員戡亂時期臨時條款」 | 不需要 |
| 引用尚未施行的條文 | 條文已公布但還沒生效 | 不需要 |
| 裁判字號查不到 | 號數寫錯、年度打錯 | 不需要 |
| **引號內的文字**不在判決或條文中 | 「判決謂：『…』」，但原文沒有這句，或少了一個「不」字 | 不需要 |
| 把**原審**或**當事人**的說法當成最高法院見解 | 引用判決裡「原審以…」那段 | 需要 |
| 書狀說法與判決**相反** | 判決說「不得單獨行使」，書狀寫「得單獨行使」 | 需要 |
| 判決裡**根本沒談**這件事 | 字號是真的，內容對不上 | 需要 |
| 民法條文內容與書狀敘述不符 | 把「無效」寫成「有效」 | 需要 |

找不到或對不上時，報告會列出**論述相近的最高法院裁判**讓你自己去看（不是建議引用）。

**配合 Word 工作**：網頁可以直接上傳 `.docx`；報告頁有「下載 Word 註解版」——在原檔每一筆引用的位置加上 Word 註解（等級、說明、原文連結），原檔格式保留。命令列用 `citecheck check 書狀.docx --out 資料夾 --word`。

## 報告怎麼看

每筆引用都有顏色**和**文字標籤（不只靠顏色）：

| 標籤 | 意思 |
|---|---|
| 🟥 請確認 | 查不到，或與裁判論述相反，請優先處理 |
| 🟧 請留意 | 查得到，但有需要留意的情形（例如已廢止、尚未施行） |
| ⬜ 無法查核／僅確認字號 | 不在本工具範圍，或只確認了字號、沒有比對內容 |
| 🟩 查得到 | 資料中查得到；有比對內容時代表與最高法院見解相符 |

每筆都附上連結（全國法規資料庫條文、司法院裁判書 PDF）、裁判主文，以及**被當成依據的那一段原文**，方便你自己核對。

## 快速開始

需要先安裝 [Docker](https://www.docker.com/)。在專案資料夾執行：

```bash
docker build -t citecheck .
```

**第一次使用：匯入資料（只需做一次）。** 資料庫不在 GitHub 上（`data/*.db` 不進版本控制），要自己下載公開資料匯入：

1. 法規：從[全國法規資料庫開放資料](https://law.moj.gov.tw/api/)下載 `FalV.xml`，放到 `data/raw/laws/`。
2. 裁判：從[司法院裁判書開放資料](https://opendata.judicial.gov.tw/)下載月份資料包，解壓縮到 `data/raw/judgments/`，每個月一個資料夾，名稱以 `YYYYMM` 開頭（例如 `202605`）。只會匯入其中「最高法院民事」的裁判。
3. 匯入並建立索引（PowerShell；bash 把 `${PWD}` 換成 `$PWD`）：

```powershell
docker run --rm -v "${PWD}:/app" -w /app citecheck citecheck ingest-laws data/raw/laws
docker run --rm -v "${PWD}:/app" -w /app citecheck citecheck ingest-judgments data/raw/judgments
docker run --rm -v "${PWD}:/app" -w /app citecheck citecheck build-index
docker run --rm -v "${PWD}:/app" -w /app citecheck citecheck stats
```

`stats` 會列出法規筆數、已匯入的裁判月份與涵蓋年度。資料庫存在 `data/citecheck.db`。逐月更新與實測耗時見 [docs/DATA_UPDATE.md](docs/DATA_UPDATE.md)。

**不想自己下載原始檔：用展示資料庫。** 已經有完整資料庫的人可以匯出一個較小的版本（全部法規＋指定年度的裁判）給別人：

```powershell
docker run --rm -v "${PWD}:/app" -w /app citecheck citecheck export-demo-db --years 114 --years 115 --out data/demo.db
```

114、115 年度約 7,500 份裁判、162 MB（2026-12-03）。拿到 `demo.db` 的人放進 `data/`，在每個指令後面加 `--db data/demo.db`（例如 `citecheck serve ... --db data/demo.db`、`citecheck check ... --db data/demo.db`）就能使用，不需要匯入。

開啟本機網頁（只有你的電腦連得到）：

```bash
docker run --rm -p 127.0.0.1:8000:8000 -v "${PWD}:/app" -w /app citecheck citecheck serve --host 0.0.0.0 --port 8000
```

用瀏覽器開 http://127.0.0.1:8000/ ，貼上書狀文字，按「開始查核」。`samples/` 裡有範本可以試。

### 啟用 AI 內容比對

分兩步：**先在同一個終端機視窗設定環境變數，再啟動並用 `-e` 把它們帶進 Docker。**

**步驟 1：設定環境變數**

PowerShell（Windows）：

```powershell
$env:CITECHECK_PROVIDER = "openai"      # 或 anthropic（預設）
$env:CITECHECK_MODEL = "gpt-6-luna"     # 範例模型；要換成別的模型就改這裡
$env:OPENAI_API_KEY = "你的金鑰"         # 用 anthropic 則改設 ANTHROPIC_API_KEY
```

macOS／Linux（bash）：

```bash
export CITECHECK_PROVIDER=openai
export CITECHECK_MODEL=gpt-6-luna
export OPENAI_API_KEY=你的金鑰
```

> `CITECHECK_MODEL` 要填 API 的**模型代號**（小寫、不含空格，例如 `gpt-6-luna`），不是產品的顯示名稱。填錯時會出現 404 或「模型不存在」之類的錯誤。

**步驟 2：啟動網頁**（`-e` 是 `docker run` 的選項，必須放在映像檔名 `citecheck` **之前**）

PowerShell：

```powershell
docker run --rm -p 127.0.0.1:8000:8000 -v "${PWD}:/app" -w /app `
  -e CITECHECK_PROVIDER -e CITECHECK_MODEL -e OPENAI_API_KEY `
  citecheck citecheck serve --host 0.0.0.0 --port 8000
```

bash：

```bash
docker run --rm -p 127.0.0.1:8000:8000 -v "$PWD:/app" -w /app \
  -e CITECHECK_PROVIDER -e CITECHECK_MODEL -e OPENAI_API_KEY \
  citecheck citecheck serve --host 0.0.0.0 --port 8000
```

開啟 http://127.0.0.1:8000/ ，勾選「同時比對內容是否相符」再按「開始查核」。用 Anthropic 時，把 `-e OPENAI_API_KEY` 換成 `-e ANTHROPIC_API_KEY`，並省略（或設為 `anthropic` 的）`CITECHECK_PROVIDER`。

> 常見錯誤：把 `-e ...` 放在 `citecheck serve` 後面，會出現 `No such option: -e`。

> 勾選「同時比對內容是否相符」時，**含有引用的句子**會傳送到外部 AI 服務。請先刪除姓名、身分證字號、地址等個人資料。不勾選時完全不對外連線。

## 判決的各方主張整理

在首頁下方的「查看一件判決的各方主張整理」輸入字號（例如 `115年度台上字第114號`），或打開 `http://127.0.0.1:8000/judgment?q=字號`，會看到：

| 區塊 | 內容 | 需要 AI？ |
|---|---|---|
| 主文與**本案結果** | 依主文判斷：廢棄發回、一部廢棄發回、廢棄自為判決、上訴駁回、再審之訴駁回 | 不需要 |
| **全文依角色分段** | 每一段標出是上訴人、被上訴人、當事人、原審或最高法院（本院）說的，依顏色區分 | 不需要 |
| **爭點對照表** | 每個爭點一列：上訴人主張、被上訴人主張、原審見解、最高法院見解，以及本院維持或不採原審、本院採哪一方的說法 | 需要（按按鈕才會呼叫） |
| **規則檢查** | 本院原文的評價用語（例如「核無違誤」「尚嫌速斷」）與表中判斷相反時提醒；本院有評價、但表中沒有列出的句子也會列出 | 不需要 |

- 爭點表每一格都附**原文句子**（AI 只能填句子編號，程式驗證句子存在、而且出自該方），點「看整段原文」可以看到整段並標出引用的句子。
- 整理一次後存在資料庫，之後打開不再呼叫 AI。換模型、提示詞版本或切段規則才需要重做，頁面會提示。
- 傳送到 AI 服務的只有公開的裁判書內容，不含你的書狀。
- 裁定通常只有最高法院的理由，只顯示分段，不整理爭點。

## 範本

| 檔案 | 預期結果 | 需要 AI？ |
|---|---|---|
| `samples/01_全部查得到.txt` | 法條與判決都查得到 | 不需要 |
| `samples/02_條次查無.txt` | 該法沒有這個條次 | 不需要 |
| `samples/03_資料庫沒涵蓋的判決.txt` | 資料庫沒有涵蓋這個年度 | 不需要 |
| `samples/04_已廢止法規.txt` | 已廢止法規 | 不需要 |
| `samples/05_找得到但主張與判決相反.txt` | 字號存在，但書狀說法與判決相反 | 需要 |
| `samples/06_捏造的判決字號.txt` | 三個在 114、115 年度內但查不到的字號，都是「請確認」 | 不需要 |
| `samples/07_引號內文字不在判決中.txt` | 引號內文字：逐字相同、含刪節號、少一個字、原文沒有這句 | 不需要 |

## 它不做什麼

- 不判斷你的主張有沒有道理、會不會勝訴。
- 不查高等法院、地方法院、刑事、行政裁判，也不查判例、決議、大法官解釋（會標示「無法查核」或列在「其他依據」）。
- 不查行政命令與地方法規（施行細則、辦法、自治條例等）。
- 資料庫可以自己更新與擴充，做法見下方「擴充與自訂」。
- 不保證資料是最新的：報告頁尾會寫出法規資料日期與已匯入的裁判月份。

---

# 第二部分：給技術人員

## 架構

```mermaid
flowchart TD
    A[書狀文字] --> B[正規化<br/>全半形、國字數字、Markdown<br/>保留原文位置對照]
    B --> C[抽取<br/>法條：法規名稱詞典＋左邊界規則<br/>裁判：法院／年度／字別／號數]
    C --> D{L1 查資料庫<br/>SQLite}
    D -->|法條| E[存在？已廢止？尚未施行？<br/>項款結構是否存在]
    D -->|裁判| F[字號存在？資料年度涵蓋？]
    F -->|查得到且要比對| G[預先切段<br/>本院／原審／當事人主張／主文]
    G --> H[轉述句標註 LLM<br/>本院段落中轉述他人的句子]
    H --> I[BM25 檢索前 5 段]
    I --> J[比對 LLM<br/>只回答：支持／相反／無關]
    J --> K[規則判定標籤<br/>依段落角色決定]
    K -->|有問題| L[全文索引 FTS5 trigram<br/>找論述相近的裁判]
    E --> M[HTML／JSON 報告]
    K --> M
    L --> M
```

判決頁（各方主張整理）沿用同一份切段結果：

```mermaid
flowchart LR
    S[切段規則<br/>本院／原審／當事人] --> P[說話者規則<br/>上訴人／被上訴人]
    P --> T[爭點表 LLM<br/>只能填句子編號]
    T --> V[程式驗證<br/>句子存在、出自該方]
    V --> R[規則檢查<br/>本案結果、評價用語、漏列]
    R --> W[判決頁]
```

## 為什麼可以相信它的判斷（防誤判設計）

這個工具的原則是**寧可說「不確定」，也不要給錯的綠色**。

1. **LLM 不決定「這是誰的見解」。** 比對用的 LLM 只看到一句主張和幾段原文，只回答每段是「支持／相反／無關」與信心分數；**不會**收到段落的角色。誰說的（本院、原審、當事人）由切段規則決定，最後的標籤由固定的規則表算出，同樣的輸入一定得到同樣的結果。
2. **LLM 不能用自己的法律知識。** 提示詞明確要求只依提供的段落判斷；沒有把握就選「無關」並給低分。信心低於門檻（0.6）的回答不計入。
3. **本院段落裡的轉述句會被拆出來。** 最高法院常寫「原審以……」再加以駁斥。第一次使用某份裁判時，會先讓 LLM 標出本院段落中「轉述原審或當事人」的句子並永久存起來；這些句子在比對時改用被轉述者的角色，不會被誤當成最高法院見解。標註失敗時，該裁判不會給綠色。
4. **互相矛盾時不給答案。** 本院段落中同時有「支持」和「相反」，結果是「不確定」，不是取高分。
5. **程序性裁定不給綠色。** 「上訴不合法」而駁回的裁定沒有實質見解，比對結果最多是「不確定」。
6. **查不到不等於不存在。** 只有在資料庫確實涵蓋該年度、而且查詢落空時，才會說「查不到」；資料沒涵蓋就明說「資料沒有涵蓋」。
7. **相近裁判的門檻更嚴。** 信心至少 0.8、該段不得含轉述句、最多列 3 筆，用語固定為「僅供自行查閱」，絕不出現「建議引用」「錯誤引用」等字眼。
8. **輸出格式錯誤就重試一次，仍失敗就標「不確定」**，不會猜。原始輸出記錄在失敗日誌供除錯。
9. **有評測工具。** `eval/` 有分類型的測試集（正確引用、當事人主張、原審見解、方向相反、張冠李戴、查無字號、範圍外、法條不符等），每次修改都可以用 `citecheck eval` 重跑比較。

## 安全與隱私

- **網頁只綁本機**：檢查 `Host` 與 `Origin` 標頭，外來網站無法替你送出查核；本文超過上限直接拒絕、不讀取。
- **貼上的文字與上傳的 Word 檔都不寫入磁碟、不記錄**：伺服器日誌只有時間、方法、路徑、狀態碼。上傳檔（.docx，5 MB 以內）只在記憶體中處理；報告頁的「下載 Word 註解版」也是從記憶體產生（最多保留 20 份、1 小時）。有測試確認貼上與上傳的內容不會出現在任何檔案或日誌中。
- **送給 AI 前自動遮蔽個人資料**：身分證字號、統一編號、電話、電子郵件、地址換成「［身分證］」等字樣再送出，報告上顯示原文與遮蔽了幾處。人名不自動遮蔽（容易誤刪法律內容），請自行刪除。
- **AI 回應無法解析時，只記錄錯誤類型與長度**（`data/llm_failures.log`），不記錄內容；要除錯時設 `CITECHECK_DEBUG_LOG=1` 才記錄內容，以 `serve` 啟動時這個設定無效。
- **自動跳脫**：報告由 Jinja2 產生並開啟 autoescape，貼上 `<script>` 只會顯示成文字。表單頁只有一段內嵌 JavaScript（送出時停用按鈕），不載入任何外部資源。
- **只在 LLM 呼叫時對外連線**；API 金鑰只從環境變數讀取，不寫入任何檔案。
- **用量上限**：每次查核最多 120 次 API 呼叫、同時最多 4 個；回應以雜湊值為檔名快取在 `data/llm_cache/`（同一個問題不會重複付費）。
- **測試**：500 多項自動測試（GitHub Actions 每次推送都會執行），全部使用假的 LLM 回應與暫存資料庫，不呼叫真實 API、不碰正式資料庫。

## 擴充與自訂

這個專案刻意把「資料」「規則」「模型」「測試」分開，每一塊都可以單獨替換或擴充，不必動到其他部分：

| 想擴充什麼 | 怎麼做 | 要不要改程式 |
|---|---|---|
| 法規與條文資料 | 換成新的全國法規資料庫 `FalV.xml` 後重新匯入 | 不用 |
| 裁判資料（更多月份、更多年度） | 放入新的月份資料夾後匯入、重建索引 | 不用 |
| 法規簡稱 | 在 `data/law_aliases.json` 加一行 | 不用 |
| 字別（台上、台抗…） | 在 `data/case_words_tps_civil.json` 加入 | 不用 |
| 深度比對的法律 | 在 `STATUTE_DEEP_CHECK_LAWS` 加入法規名稱 | 改一行 |
| LLM 供應商或模型 | 設環境變數；或實作 `complete(system, user, max_tokens)` 這一個方法 | 不用／新增一個類別 |
| 切段規則、提示詞 | 修改後調高版本號，舊的索引與整理結果會自動失效、重做 | 改程式 |
| 測試題與評測 | 在 `eval/` 加題目，用指令評測 | 不用 |

下面逐項說明。**擴充的邊界**請一併看最後的「目前的限制」。

### 1. 匯入新的法規與裁判資料

資料來源：
- 法規：[全國法規資料庫開放資料](https://law.moj.gov.tw/api/) 的 `FalV.xml`（含已廢止法規）。
- 裁判：[司法院裁判書開放資料](https://opendata.judicial.gov.tw/)，每月一包；只匯入其中「最高法院民事」資料夾（字號開頭 `TPSV`）。

```bash
citecheck ingest-laws data/raw/laws              # 放 FalV.xml 的資料夾；整份重新匯入
citecheck ingest-judgments data/raw/judgments    # 各月份資料夾，資料夾名稱以 YYYYMM 開頭
citecheck build-index                            # 切段與全文索引；只處理新加入的裁判
citecheck stats                                  # 確認筆數、月份、涵蓋年度、法規是否過期
```

- **法規是整份重新匯入**：`ingest-laws` 會先清空法規與條文表再匯入，所以每次都要提供完整的 `FalV.xml`，不能只追加幾條。要「新增自己的條文」，目前的做法是把條文寫成與 `FalV.xml` 相同格式的 XML 併入該檔後重新匯入；沒有另外的「自訂條文」指令。
- **裁判資料是增量的**：已匯入的月份重複匯入不會重複；新月份放進來再執行 `ingest-judgments`、`build-index` 即可。完整步驟（只解出最高法院民事、迴歸檢查、實測耗時）見 [docs/DATA_UPDATE.md](docs/DATA_UPDATE.md)。
- 裁判月份資料夾要以 `YYYYMM` 開頭（例如 `202605` 或 `202605--(更新日)`），程式靠它判斷資料涵蓋哪些年度。缺漏的月份會讓該年度被視為「未涵蓋」，此時查不到的字號會標成「資料沒有涵蓋」而不是「查不到」。
- 法規資料超過 90 天沒更新，`stats` 與報告頁尾都會提醒。
- 修改切段規則後執行 `citecheck build-index --rebuild` 整個重做。

### 2. 法規簡稱（別名）

書狀常用簡稱。在 `data/law_aliases.json` 加一行「簡稱 → 正式名稱」即可，正式名稱必須與法規資料庫完全相同：

```json
{
  "勞基法": "勞動基準法",
  "消保法": "消費者保護法",
  "你的簡稱": "正式法規名稱"
}
```

不需重新匯入，下次查核即生效。

### 3. 深度比對的法律範圍

目前只有**民法**會檢查「項、款是否存在」以及（使用 AI 時）「條文內容與書狀敘述是否相符」；其他法律只確認條號存在。要加入其他法律，修改 `src/citecheck/statute_check.py`：

```python
STATUTE_DEEP_CHECK_LAWS = ["民法", "民事訴訟法"]
```

注意：項款結構的解析與比對提示詞只用民法驗證過。加入新法律後，請先為它寫幾題測試題（見下一節）並跑評測，確認不會產生誤報再使用。

### 4. 自己的測試題

測試集是 `eval/*.jsonl`，一行一題。格式與標註規則見 `docs/TESTSET_GUIDE.md`；最簡單的一題長這樣：

```json
{"id": "X01", "category": "A", "brief_text": "按……，最高法院115年度台上字第114號判決意旨參照。",
 "citations": [{"type": "JUDGMENT", "raw": "最高法院115年度台上字第114號判決",
                "gold_status": "FOUND", "gold_l2": "COURT_HOLDING", "gold_jid": "TPSV,115,台上,114,20260304,1",
                "gold_passage": "判決中支持這個說法的原文"}]}
```

```bash
citecheck eval eval/my_tests.jsonl --out eval/results --no-l2   # 只評法條與字號，不需 API
citecheck eval eval/my_tests.jsonl --out eval/results           # 含內容比對
citecheck eval-retrieval eval/my_tests.jsonl                    # 金標段落在檢索中排第幾（不需 API）
citecheck eval-suggest eval/my_tests.jsonl                      # 相近裁判搜尋能否找回原判決（不需 API）
```

錯誤明細輸出到 `--out` 資料夾的 `errors.csv`。請**不要**因為系統答錯就改金標。

### 5. 換用其他模型

| 環境變數 | 用途 |
|---|---|
| `CITECHECK_PROVIDER` | `anthropic`（預設）或 `openai` |
| `CITECHECK_MODEL` | 模型名稱 |
| `ANTHROPIC_API_KEY`／`OPENAI_API_KEY` | 金鑰 |
| `CITECHECK_OPENAI_BASE_URL` | 相容 OpenAI 的其他伺服器（例如本機 Ollama：`http://host.docker.internal:11434/v1/chat/completions`） |
| `CITECHECK_TIMEOUT` | 單次請求秒數，預設 60；本機模型可調大 |
| `CITECHECK_REASONING_EFFORT` | 推理模型的思考程度，預設 `low`；`off` 不送此參數 |
| `CITECHECK_PRICE_IN`、`CITECHECK_PRICE_OUT` | 每百萬輸入／輸出 token 的美元單價（請依服務商官方價目填入）；有設定時報告底部顯示估計費用 |
| `CITECHECK_DEBUG_LOG` | 設為 `1` 時，AI 回應無法解析會把回應內容寫進失敗日誌（只對命令列有效，`serve` 時無效） |
| `CITECHECK_OFFLINE` | 設為 `1` 時只用快取、完全不連網（展示用，見 `demo/README.md`）；不需要金鑰 |

要接上其他 LLM 服務，只要實作一個方法 `complete(system, user, max_tokens) -> str`（見 `src/citecheck/llm.py` 的 `LLMClient`），再在 `client_from_env()` 加一個供應商名稱即可；快取、重試、呼叫上限都在這個介面之外處理，不用重寫。

換模型後建議先跑一次 `citecheck eval eval/testset_v2.jsonl --out eval/results_新模型`，比較結果再使用。

## 目前的限制（擴充的邊界）

- **法規**：只收全國法規資料庫的「法律」，**不收行政命令與地方法規**（施行細則、辦法、自治條例等），書狀引用時會標示「無法查核」。
- **裁判**：只匯入「最高法院民事」判決與裁定（程式只讀資料夾名稱為「最高法院民事」的檔案）。要支援其他法院或刑事、行政裁判，需要修改匯入、範圍判斷與切段規則，不只是加資料。
- **深度比對**：目前只用民法驗證過；其他法律不會檢查項款與內容。
- **資料涵蓋**：查不到字號時能不能說「查不到」，取決於你匯入了哪些月份；少一個月，該年度就會被視為未涵蓋。
- **評測**：測試集可以自行擴充（見上方「自己的測試題」），建議用它在改動前後比較結果。

## 命令列

在 Docker 內執行（PowerShell；bash 把 `${PWD}` 換成 `$PWD`、行尾的 `` ` `` 換成 `\`）：

```powershell
# 只查是否存在（不需 AI、不需環境變數）
docker run --rm -v "${PWD}:/app" -w /app citecheck citecheck check 書狀.txt --out out/r1 --no-l2

# 含內容比對（需先設好環境變數，見上方「啟用 AI 內容比對」）
docker run --rm -v "${PWD}:/app" -w /app `
  -e CITECHECK_PROVIDER -e CITECHECK_MODEL -e OPENAI_API_KEY `
  citecheck citecheck check 書狀.txt --out out/r1
```

支援 `.txt`（UTF-8）與 `.docx`。輸出 `report.html` 與 `report.json`。

判決的爭點對照表：

```powershell
# 印出一件判決的爭點對照表（沒有結果時會呼叫 AI）
docker run --rm -v "${PWD}:/app" -w /app -e CITECHECK_PROVIDER -e CITECHECK_MODEL -e OPENAI_API_KEY `
  citecheck citecheck issues "115年度台上字第114號"

# 抽樣 20 份判決產生爭點表，寫到 docs/issues_samples/
docker run --rm -v "${PWD}:/app" -w /app -e CITECHECK_PROVIDER -e CITECHECK_MODEL -e OPENAI_API_KEY `
  citecheck citecheck issues-samples --n 20

# 用「另一個」模型複核同一批爭點表的忠實率與涵蓋率（不能和 CITECHECK_MODEL 相同）
docker run --rm -v "${PWD}:/app" -w /app -e CITECHECK_MODEL -e CITECHECK_REVIEW_MODEL -e CITECHECK_REVIEW_PROVIDER `
  -e OPENAI_API_KEY -e ANTHROPIC_API_KEY citecheck citecheck issues-review --n 20
```

`issues-review` 輸出 `docs/issues_samples/_review.md`（忠實率門檻 0.90、涵蓋率門檻 0.80）與逐格的 `_review.jsonl`。數字都是 AI 對 AI 的檢查，未經人工複核。

## 開發

```bash
docker build -t citecheck .
docker run --rm -v "${PWD}:/app" -w /app citecheck pytest -q
```

- 程式碼：`src/citecheck/`（`extract` 抽取、`verify` L1、`segment` 切段、`prep` 轉述句、`retrieve` 檢索、`judge` 比對與規則、`statute_check` 法條比對、`suggest` 相近裁判、`report`／`templates` 報告、`server` 網頁）。
- 判決頁：`segment`（切段規則第 4 版）、`sides` 說話者、`issues` 爭點表（提示詞第 2 版，逐句引用）、`court_rules` 本案結果與評價用語、`judgment_view`、`issues_review` 複核。
- 規格：`SPEC.md`～`SPEC_V5.md`；切段規則：`docs/SEGMENT_RULES.md`；資料表：`docs/DATA_SCHEMA.md`；進度與已知問題：`docs/PROGRESS.md`、`docs/REVIEW_V5.md`。
- GitHub Actions（`.github/workflows/tests.yml`）在每次推送與 pull request 時執行全部測試；測試不需要資料庫、不呼叫任何 API。
- `data/raw/`、`data/*.db`、`data/llm_cache/` 不進版本控制。

## 授權

程式碼：MIT，見 [LICENSE](LICENSE)。

資料：法規來自法務部全國法規資料庫、裁判來自司法院資料開放平臺，依[政府資料開放授權條款－第 1 版](https://data.gov.tw/license)利用；報告頁尾都註明資料來源。散布展示資料庫（`demo.db`）時，請一併保留這段來源與授權說明。
