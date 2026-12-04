# 進度紀錄

## 骨架（Phase 0 之前）
- 建立目錄結構、pyproject.toml（requires-python >=3.11）、Dockerfile（python:3.11-slim）、data/law_aliases.json（規格 6.3 固定內容）。
- 專案根目錄即 laws_test（非 citecheck/ 子目錄）。
- Phase 0 已完成資料檢查，見 docs/DATA_SCHEMA.md；等待使用者確認 §D 待確認問題。

## Phase 1 — 匯入（完成）
- 實作 db.py、ingest_laws.py、ingest_judgments.py、cli.py（ingest-laws / ingest-judgments / stats）。
- 結果：法規 1029（排除 322 部廢止）、條文 40954、判決 2521、案號年度 110~115、裁判日期 20260203~20260827；與 Phase 0 統計一致。重跑兩次判決數不變。
- pytest（Docker python:3.11-slim）4 項通過；測試用假資料在 tests/fixtures（法規 XML）與測試內動態產生（判決）。
- 決議：涵蓋範圍以「案號年度」min~max 判斷（meta: year_min/year_max）；doc_kind 的提案裁定、大法庭裁定歸為「裁定」。
- 與規格不符／備註：法規來源為 XML；pyproject 等檔案曾含 BOM，已移除。執行方式：`docker run --rm -v <專案>:/app -w /app citecheck citecheck stats`。
- 未解：meta 尚未記錄大法庭判斷（Phase 2 以字別含「大」處理）。

## Phase 2 — 抽取與 L1（完成）
- 實作 models.py、normalize.py、extract.py、verify.py、report.py（JSON）、`check --no-l2`（可加 `--db`）。pytest 58 項全過（Docker python:3.11）。
- 測試涵蓋：§6.1 各轉換、J1–J10、S1–S10、主張句、L1 各狀態（含 AMBIGUOUS、DATA_NOT_COVERED）、端到端報告。
- 實測（假書狀 tests/fixtures/fake_brief.txt 對真實資料庫）：FOUND／ARTICLE_NOT_FOUND／UNRESOLVED_REF／OUT_OF_SCOPE／DATA_NOT_COVERED 皆正確。

### 我做的解讀（規格未明寫，請確認）
1. 連列引用（J5/J6）：尾端的「判決／裁定」套用到同一串所有案號。
2. 最高法院但字別不在民事字別清單（如台非）→ OUT_OF_SCOPE；字別含「大」→ OUT_OF_SCOPE。
3. 案號前沒有可辨識的法院名（且非「同院」可承接）→ 不列入引用，記入 warnings。法院名僅辨識：最高法院、最高行政法院、同院、智財法院、憲法法庭、臺灣○○地方法院、（臺灣）高等法院（含分院）。
4. 單獨的「第N條」（無法規名、無「同法」、不在頓號／及／至 連列中）一律 UNRESOLVED_REF，即使前文出現過法規。
5. 條文連列分隔詞：、 及 暨 與 或 至（不含逗號）。
6. 「同條」承接前一筆法條引用的法規與條號；「同法」承接前一筆的法規。
7. 條號只認「第N條(之M)」；法規簡稱只用 data/law_aliases.json 固定內容。
8. 主張句字數門檻（15 字）只計文字／數字，不計標點空白；併入前一句以「，」連接。
9. normalize 對整份書狀做（含 臺→台），Span 與 raw 皆為正規化後文字；原文版本尚未保留（Phase 5 顯示時再議）。

### 已知限制
- 法院名稱若不是上述形式（如「臺北地院」簡稱）不會辨識。
- 資料庫僅 110–115 案號年度，書狀引用常見的舊判決多為 DATA_NOT_COVERED。

## Phase 3 — 切段（完成，等待人工檢查）
- 實作 segment.py；規則與驗證見 docs/SEGMENT_RULES.md；tests/test_segment.py（pytest 共 65 項全過）。
- 樣本：docs/segment_samples/（20 份判決，seed=42，另有 _summary.md）；重新產生：`python -m citecheck.segment`。
- 全部 336 份判決：理由段 UNKNOWN 1.4%（規格起始清單為 10.4%），未達 §11 的三成門檻。
- 與規格不符／新增：新增「當事人陳述句」判定；header／footer 另列 part，Phase 4 擬略過（待確認）。
- **在你確認前不進 Phase 4。**

## Phase 4 — L2（完成）
- 實作 retrieve.py（400 字 passage、字元 bigram BM25、前 5 筆）、llm.py（AnthropicClient、MockClient、磁碟快取 CachingClient）、judge.py（逐字提示、JSON 驗證、§7.5 規則）；`check` 不加 `--no-l2` 時執行 L2。pytest 共 83 項通過，全程不呼叫真實 API。
- 以 MockClient 對真實資料庫整合測試：流程可跑通（檢索 → 提示 → 解析 → 規則）。**尚未用真實 API 跑過**（需設定 CITECHECK_MODEL、ANTHROPIC_API_KEY）。
- 實作時的決定：
  1. 檢索略過 header／footer（retrieve.INCLUDE_HEADER_FOOTER=False），與規格「UNKNOWN 也納入」不同；案號、當事人、法官名單無說理內容。
  2. 判決段落不足 5 段時，提示詞省略缺的 `[n]` 行，其餘格式不變。
  3. 解析失敗時，重試前會從快取刪除該壞回應，避免重試又讀到同一個壞結果。
  4. 檢索不到任何段落（主張句去除引用後為空）→ UNCERTAIN。
  5. AnthropicClient 重試 2 次與 60 秒逾時由 SDK 設定；temperature 固定 0（若所選模型拒絕該參數會報錯，屆時再議）。
- **發現的問題（影響 L2 準確度）**：切段只用判決驗證。裁定的理由段 UNKNOWN 高達 22.6%（1268 / 5617 段），2185 份裁定中 486 份過半段落為 UNKNOWN。原因：裁定常以「一、上訴第三審法院，非以…」直接說理，沒有「本院／按／查」標記。被引用的若是裁定，其最高法院見解可能落入規則 5 → UNCERTAIN。建議：為裁定補充標記詞或在 Phase 5 先量測 UNCERTAIN 比例再決定。

### Phase 4 後續：裁定切段補強
- segment.py：私人使用區字元視為編號；裁定理由段起始角色改為 SUPREME_COURT。pytest 86 項通過。
- 裁定理由段 UNKNOWN 22.6% → 0.0%；判決維持 1.4%。詳見 docs/SEGMENT_RULES.md §6，含誤判風險。
- 裁定樣本：docs/segment_samples_ruling/（20 份，seed=42；重新產生 `python -m citecheck.segment --ruling`），等待人工檢查。

## Phase 5 — 報告與評測（完成）
- report.py：`render_html`／`write_html`（Jinja2 模板 templates/report.html.j2，單一檔案、無外部資源、無 JavaScript）；狀態中文說明集中在 `ZH` 字典；顏色規則 `color_of`；固定頁尾聲明。`check` 同時輸出 report.json 與 report.html。
- evaluate.py：抽取召回率、L1 正確率、L2 問題偵測召回率／誤報率／不確定率、混淆矩陣；`eval` 指令輸出 metrics.json、errors.csv（含空白的 cause 欄供人工填錯誤原因）。
- tests/fixtures/fake_testset.jsonl（5 題 7 筆）以 `eval --no-l2` 驗證，與手算一致：抽取 6/7、L1 5/6；L2 指標另以手算案例測試。pytest 共 92 項通過。
- 評測定義的解讀：配對時系統引用須同類型且 Span 重疊（以正規化後文字定位金標 raw）；未被抽到的金標在 L2 偵測召回率算「未偵測」，在誤報率不計；不確定率分母＝已配對且金標 L2 不是 NOT_RUN 的判決引用；混淆矩陣橫軸多一欄 MISSING（未抽到）。
- 判決顏色：L1 為 FOUND 時依 L2 標籤上色（COURT_HOLDING 綠；CONTRADICTED 紅；PARTY_ARGUMENT／LOWER_COURT_VIEW 橘；其餘灰，含 NOT_IN_JUDGMENT，依規格）；L1 非 FOUND 依 L1 狀態。
- 尚未做：eval/testset.jsonl（由你依 docs/TESTSET_GUIDE.md 製作）；尚未用真實 API 跑 L2。

### 加入 OpenAI（ChatGPT API）支援（依使用者要求）
- llm.py：新增 `OpenAIClient`（標準函式庫 urllib 直接呼叫 Chat Completions，**未新增套件**）與 `client_from_env()`；以環境變數 `CITECHECK_PROVIDER=openai` 切換（預設 anthropic）。需 `CITECHECK_MODEL`、`OPENAI_API_KEY`。
- 設定同 Anthropic：temperature 0、600 輸出 token（參數名 max_completion_tokens）、60 秒逾時、失敗重試 2 次。
- 偏離規格處：若所選模型拒絕 temperature=0（部分新模型如此），改用模型預設值重試一次並在 stderr 警告。
- pytest 95 項通過（HTTP 以假回應測試，未呼叫真實 API）。尚未用真實 API 跑過。

### 冒煙測試集（tests/fixtures/fake_smoke_testset.jsonl）
- 5 題，全部引用同一份真實判決（TPSV,114,台上,1281，廢棄發回），分別對應 A（本院見解）、B（當事人抗辯）、C（原審見解）、D（相反）、E（無關）。**標註者只有 Claude 一人，僅供冒煙測試，不可當正式評測。**
- `eval --no-l2`：抽取 5/5、L1 5/5。檢索（不用 API）：A、B、C、D 的第一名段落角色都符合預期；C 另有一個本院段落（seg18「原審雖…認定…」複述原審見解）也在前 5，可能讓 C 被判成 COURT_HOLDING（切段以段落為單位的已知限制）。
- OpenAI：Luna 在 C 題兩次回傳空內容（推理 token 用完 600 上限）。改為送 `reasoning_effort`（預設 low，環境變數 CITECHECK_REASONING_EFFORT 可覆寫，off 為不送）；API 拒絕 temperature 或 reasoning_effort 時各自省略並警告。max_completion_tokens 仍為 600。空回應時印出 finish_reason 與 reasoning_tokens；解析失敗的原始回應記於 data/llm_failures.log。
- 冒煙測試（gpt-6-luna，reasoning_effort=low，5 題）：抽取 5/5、L1 5/5、L2 不確定率 0%；L2 答對 A、B、D、E，C（原審見解）被判成 COURT_HOLDING。快取回應顯示 C 的第 1 筆（原審段落）與第 2 筆（本院段落「原審雖依…認定…，然…程序瑕疵」複述原審認定）皆 SUPPORTS → 規則 1。屬已知限制：角色以段落為單位，本院段落內複述原審見解時會被當成本院見解。是否改為句子層級的角色判定（規格固定項目）待決；建議先用 30 題正式測試集統計此類錯誤的頻率。

### 測試集輔助（eval/make_candidates.py → eval/candidates.md）
- 產生挑題用清單：12 份「廢棄」判決（C 類與 A/D/E 素材）、12 份「上訴駁回」判決（B 類與 A/D/E 素材），各附本院／當事人／原審段落節錄；6 個已確認資料庫 0 筆的改號字號（F 類）；已刪除條文與不存在條號素材（法條題）。重新產生：`python eval/make_candidates.py`（seed=42）。
- 角色為規則式切段結果，僅供挑題；金標必須由兩位標註者回判決全文獨立確認。30 題本身（含金標）尚未製作，eval/testset.jsonl 待標註者完成。

### 30 題測試集（eval/testset.jsonl，單一 AI 標註者）
- 由 eval/build_testset.py 產生並自動驗證；詳見 docs/TESTSET_STATUS.md。`eval --no-l2`：抽取 42/42、L1 42/42。L2 尚待用真實 API 跑（25 次呼叫）。未達 TESTSET_GUIDE 的雙人獨立標註要求，結果不能當正式證據。

### 30 題 L2 評測結果（gpt-6-luna，reasoning_effort=low，無 temperature；單一 AI 標註者；25 次 API 呼叫）
- 抽取 42/42、L1 42/42；L2 問題偵測召回率 15/15、誤報率 0/10、不確定率 0/25（皆達 TESTSET_GUIDE §5 的「繼續」門檻，但樣本小、單一標註者，不能當正式證據）。
- 逐題標籤正確率 17/25：A 10/10、D 3/3、E 2/2、B 1/5、C 1/5。B、C 的 8 個錯誤全部被判成 CONTRADICTED（不是 PARTY_ARGUMENT／LOWER_COURT_VIEW）。
- 原因（由快取回應重建）：B、C 題的設計是「最高法院明確不採」，所以本院段落必然與書狀主張相反 → §7.5 規則 2（本院 CONTRADICTS）先於規則 3、4。8 題中 6 題另有原審／當事人段落判 SUPPORTS（B02、B03、C02–C05），另 2 題（B01、B05）檢索到的當事人段落被判無關。屬規格規則順序與指南 B／C 定義的衝突，不是模型判斷錯誤。
- 未依結果修改金標（TESTSET_GUIDE §2.7）。
- **決定（使用者）**：維持規格 §7.5 的規則順序，不修改程式。報告 L2 結果時需同時寫出「問題偵測 15/15」與「逐題標籤 17/25」，並說明 B、C 類被判為 CONTRADICTED 的原因。金標不修改。

### 測試集人工複核工具
- eval/make_review_sheet.py → eval/review/review_sheet.html：盲測複核表（只顯示書狀與判決全文，不顯示金標），25 題（L2 金標非 NOT_RUN 者）；答案暫存於瀏覽器，可匯出 review_answers.json。
- eval/compare_review.py：比對複核者答案與金標，算初次一致率並列出不一致題目；`--apply` 只寫 annotators／agreed_first_pass，**不改金標**。F、G 類與法條狀態是資料庫可驗證的事實，不需人工標註。

## SPEC_V2 Phase A

### 1. 完成了什麼（對應 SPEC_V2 §4）
- A0：`git init` 並 commit（`chore: snapshot before SPEC_V2`）；`.gitignore` 加 `data/*.db`、`data/llm_failures.log`、`out/`；§3 的 Enum、模型欄位、資料表一次加好（`SCHEMA_VERSION = 2`）；舊資料庫改名 `data/citecheck.v1.db`，`connect()` 對舊結構報錯。
- A7：`strip_markdown`（`**`、`__`、反引號；行首 `#`、`- `、`* `、`> `）。
- A8：`normalize_with_map` 與 `_sub`；`Report.original_text`；每筆引用（含 `other_authorities`、`unrecognized`）的 `original_span`；HTML 全文改顯示原文，重疊時後一筆從前一筆結尾開始上色。
- A1：`boundary_ok` 與兩個常數（逐字）；`data/law_aliases.json` 新增「刑法」「憲法」。
- A2：`NON_STATUTE_SUFFIXES`、`BACKREF_SUFFIXES`、`ORDER_SUFFIXES`（逐字）與五段判斷表；`verify_statute` 不覆蓋 `LAW_NAME_UNCERTAIN`、`LAW_OUT_OF_SCOPE`。
- A11：廢止法規匯入（`repealed=1`），詞典含廢止法規名稱，`LAW_REPEALED`，`stats` 分開顯示。
- A9：`url`、`pcode`、`pdf_url` 入庫；`verify` 填 `law_url`／`article_url`／`pdf_url`（`ARTICLE_URL` 常數定義在 `verify.py`，`report.py` 重新匯出）。
- A10：`effective_date`、`effective_note` 入庫；`articles_in_note`；`not_in_force_note`＋`structure_unchecked`。
- A3：`judgments.month`、`months_imported`、`covered_years`、新的 `verify_judgment` 流程（先查資料庫、查不到才看涵蓋範圍）、`stats` 新增三行與低筆數月份、`data_coverage` 填 `months_imported`／`covered_years`。
- A4：`domain_stated`；A5：`判例`／`決議` 為 OUT_OF_SCOPE；A6：沒寫法院時依字別推定；A12：`other_authorities`；A13：`unrecognized`。
- `extract_full()` 回傳 `ExtractResult`（含 `other_authorities`、`unrecognized`）；`extract_all()` 保留，仍回傳三元組。
- 重新匯入：8 個月（202305、202602–202608）、3,030 筆判決；法規 1,029 現行、322 廢止、47,377 條。`stats` 輸出：已涵蓋的案號年度「無」（缺漏月份 32 個：202306–202601）。詳見 `docs/DATA_SCHEMA.md` §E。

### 2. 我做的解讀（文件沒寫到、我自己決定的地方）
1. `verify_judgment`：同一字號查到多筆、且書狀寫的 `doc_kind` 一筆都對不上時 → `AMBIGUOUS`（不是查無）。理由：資料庫確實有這個字號，標成紅色「查無」違反 §0 的優先順序。
2. A2 的 `run` 只取「緊鄰」`第N條` 前面的連續中文字，不跳過空白。
3. A12 的「決議」比對在 `normalize` 之後的文字上做；`normalize` 已把 `第七四八號` 轉成 `第748號`，所以 `raw` 是阿拉伯數字寫法。
4. `ARTICLE_URL` 常數放在 `verify.py`（`verify_statute` 要用，`report.py` 又 import `verify`，放在 `report.py` 會循環 import）；`report.py` 從 `verify` 匯入，`report.ARTICLE_URL` 仍可用。
5. A9「條號不符合 `^\d+(-\d+)?$` 只給 `law_url`」：資料庫裡純數字條號（如憲法增修條文的 `1`）符合該式，所以也會有 `article_url`；只有真正帶其他寫法的條號才只給法規連結。
6. `main_text`（§11）在 `verify_judgment` 查得到時就用 `segment()` 取出 `part == "main"` 的段落、以換行相接填入。
7. 暫時讓 `report.ZH`、`color_of` 認得新狀態（文字照 §11.2、§11.3 的說明文字，顏色依 §11.1 的等級對應），避免報告當掉；完整的四等級重寫（`level_of`）留給後面的 Phase。
8. `A6`：沒寫法院、字別在清單內時，`last_court`（供「同院」承接用）不更新，因為這個法院不是書狀寫出來的。

### 3. 被調整預期值的既有測試
| 測試 | 原預期 | 新預期 | 對應 |
|---|---|---|---|
| `test_ingest_laws` | 回傳 `{"laws":2,"articles":4,"abolished_skipped":1}`；廢止法不在 `laws` | 回傳 `{"laws":2,"repealed":1,"articles":5}`；廢止法 `repealed=1` | A11 |
| `test_ingest_laws_idempotent` | 條文 4 筆 | 5 筆（廢止法條文也匯入） | A11 |
| `test_court_missing_is_skipped_with_warning` → `test_court_missing_is_inferred_for_supreme_civil_case_word` | 找不到法院 → 略過並警告 | 字別在清單內 → 輸出，`court_inferred=True`，無警告 | A6 |
| `test_judgment_not_found_in_scope` | 115 台上 8888 → `NOT_FOUND_IN_SCOPE` | 書狀寫「民事」→ `NOT_FOUND_IN_SCOPE`；沒寫 → `NOT_FOUND_CIVIL_ONLY` | A3、A4 |
| `test_eval_no_l2_matches_hand_computation`（含 `fake_testset.jsonl`） | 抽取 6/7、L1 5/6、錯誤 2 列（E01 抽取失敗） | 抽取 7/7、L1 6/7、錯誤 1 列（E01 改為推定法院後抽得到）；B01 的 raw 改為「…第8號民事判決」，維持金標 `NOT_FOUND_IN_SCOPE` | A3、A4、A6 |
| `test_report.py` 的 `test_colors_follow_spec` 等 | 書狀「…第99號判決」→ 紅 | 書狀改寫「…第99號民事判決」仍為紅 | A3、A4 |
| 各測試資料庫 fixture | `INSERT … VALUES` 位置參數；以 `year_min`／`year_max` 當涵蓋 | 改用具名欄位；加 `months_imported` | §3.3、A3 |

### 4. pytest
136 項通過（Phase A 之前 96 項）。

### 5. 評測數字（AI 標註，未經人工複核；沒有 API 金鑰，全部加 `--no-l2`）
- `eval/testset.jsonl`（v1）：Phase A 之前 → 之後
  - 抽取召回率 42/42 → 42/42
  - L1 正確率 42/42 → **39/42（92.9%）**
  - 變差的題號：**F01、F02、F03**（最高法院 115 年度台上字第 7756、3081、2224 號）。原因：金標 `NOT_FOUND_IN_SCOPE`，現在是 `DATA_NOT_COVERED`——資料缺 202601，115 年度不算已涵蓋（§4 A3 已預告）。
- `eval/testset_v2.jsonl`：尚不存在（Phase T 才建）。

### 6. 沒做或沒驗證的事
- 還沒有用真實資料庫對真實判決的全文做 A1／A2 的大量量測（SPEC_V2 的 99.3% 是它自己量的）。
- A12／A13 的規則只用單元測試驗證。
- HTML 報告改顯示原文後，只有單元測試涵蓋（沒有開瀏覽器檢查版面）。
- §11 的四等級顯示、`level_of`、頁首聲明等尚未實作（後面的 Phase）。

## SPEC_V2 Phase T

### 1. 完成了什麼（對應 SPEC_V2 §5）
- T1–T4：`eval/build_testset_v2.py` 產出 `eval/testset_v2.jsonl`（94 題，15 題 Markdown 樣式），自動驗證全部通過。
- T5：36 題由 36 個子代理各自獨立第二次標註；初次一致 35/36（97.2%），唯一不一致 B06 已重讀定案並記錄。`eval/apply_second_annotation.py` 負責合併。詳見 `docs/TESTSET_STATUS.md`。
- T6：`evaluate.py` 支援 `requires_covered_year`（`skipped_not_covered`）、`gold_statute_l2`（法條不符偵測率、誤報率、混淆矩陣）、`gold_not_in_force`／`gold_other_authorities`／`gold_unrecognized`（符合／總數）、綠色精確率、有效判斷率、逐題標籤正確率；`errors.csv` 增加 `STATUTE_L2_MISMATCH`；`citecheck eval` 同時印出這些指標。
- B1 的 `parse_article`（`src/citecheck/statute_check.py`，附 9 個測試）先於 Phase T 實作；對本機資料庫的民法 1,374 條現行條文全部可解析、0 條回傳 None（用一次性腳本檢查，沒有寫成讀取 `data/citecheck.db` 的測試）。

### 2. 我做的解讀
1. 題目的 `id` 沿用「類別代碼＋兩位流水號」，因此 S1–S11 的 id 是 `S101…`、`S601` 這樣（類別為 `S6` 時流水號接在後面）。
2. 帶 Markdown 的 15 題：A 2、B 1、C 1、D 1、E 1、F1 1、S1 2、S2 1、S3 1、S6 1、S7 1、G 1、其他依據 1；樣式輪流用 `**粗體**`、行首 `- `、行首 `> `。
3. 「重新讀全文後定案」的金標改動只發生在 B06（見 TESTSET_STATUS）；所有金標都在跑系統之前定案。
4. 子代理傳題方式：每題的提示詞寫成 `out/t5/<題號>.txt`（不含金標、gold_passage、note），請子代理只讀那一個檔案；規格要求「給它」這些資料，我認為檔案傳遞等價，但獨立性靠指示。
5. 決議字號（68 年度第 13 次民事庭會議決議(一)）沒有在資料裡找到可驗證的真實案例；該題不描述決議內容，只測試抽取。判例字號同理（G 類第 3 題）。

### 3. 被調整預期值的既有測試
無（Phase T 只新增測試）。

### 4. pytest
149 項通過（Phase A 結束時 136 項）。

### 5. 評測數字（AI 標註，未經人工複核；沒有 API 金鑰，全部 `--no-l2`）
- `eval/testset.jsonl`（v1）：Phase T 之前 → 之後：抽取 42/42 → 42/42；L1 39/42 → 39/42（沒有變化）。
- `eval/testset_v2.jsonl`（新）：Phase T 之前沒有 → 之後：抽取 91/91；L1 75/84（略過 7 筆年度未涵蓋）；錯誤 9 筆 = S6 5 題、S7 4 題，原因：Phase B 才會實作項、款檢查。

### 6. 沒做或沒驗證的事
- 沒有跑 L2（沒有 API 金鑰）；`citecheck eval` 的 L2 與法條 L2 指標只用單元測試驗證。
- 第二次標註的獨立性（見解讀 4）；判例、決議字號沒有對照官方來源。
- 第二次標註只涵蓋 36 題（A–E、I）；其餘題目金標由資料庫或字號事實決定。

## SPEC_V2 Phase B

### 1. 完成了什麼（對應 SPEC_V2 §6）
- B1：`check_structure` 接進 `verify_statute`（只在 `FOUND`、法規為「民法」、不是尚未施行條文時做）：項數超出 → `PARAGRAPH_NOT_FOUND`；款不在該項的款號清單 → `SUBPARAGRAPH_NOT_FOUND`（沒寫項且只有 1 項時看第 1 項；沒寫項且有多項時不檢查，`structure_unchecked=True`）；無法解析或不是民法 → `structure_unchecked=True`。兩種「不存在」狀態仍附 `article_text`。
- B2：`attach_statute_claims`（`extract.py`）、`STATUTE_SYSTEM_PROMPT`／`STATUTE_USER_TEMPLATE`（逐字）、`STATUTE_PROMPT_VERSION = 1`、`article_label`、`apply_statute_l2`（已接進 `build_report`）：只對「FOUND＋民法＋非尚未施行」的引用呼叫；條文超過 3,000 字不呼叫、標 `UNCERTAIN`；一筆一次呼叫；解析失敗重試 1 次（失敗回應記入 `data/llm_failures.log`），兩次失敗標 `UNCERTAIN`；`confidence >= 0.6` 才採信，否則 `UNCERTAIN`；`l2_confidence` 存 LLM 回的值。
- 報告顏色：法條 `FOUND` 且 `MISMATCH` 暫時用橘色（完整的四等級顯示留給 Phase D）。

### 2. 我做的解讀
1. `statute_check.py` 從 `judge.py` 匯入 `CONFIDENCE_THRESHOLD` 與 `_log_failure`（重用既有的失敗記錄）。
2. 法條 L2 的快取、重試與記錄沿用 `CachingClient`／`query_llm` 的作法；快取鍵含完整提示詞，所以提示詞版本改變時不會誤用舊結果。
3. `apply_statute_l2` 在 `client=None` 時把所有引用設為 `NOT_RUN`（包含不符合資格者）。
4. 主張句超過 300 字時，在該句內取「引用結尾往前 200 字到往後 100 字」，不超出句界。

### 3. 被調整預期值的既有測試
無。

### 4. pytest
174 項通過（Phase T 結束時 149 項）。

### 5. 評測數字（AI 標註，未經人工複核；沒有 API 金鑰，全部 `--no-l2`）
- `eval/testset.jsonl`（v1）：Phase B 之前 → 之後：抽取 42/42 → 42/42；L1 39/42 → 39/42（沒有變化；F01–F03 仍因 115 年度未涵蓋而為「資料未涵蓋」）。
- `eval/testset_v2.jsonl`：抽取 91/91 → 91/91；L1 75/84 → **84/84**（Phase T 的 9 個錯誤 S6、S7 全部修正）。沒有變差的指標。
- 法條 L2 指標（不符偵測率、誤報率、混淆矩陣）：**未執行**（沒有 `CITECHECK_MODEL` 與 API 金鑰）。

### 6. 沒做或沒驗證的事
- 沒有用真實 API 跑過法條 L2；提示詞只用 `MockClient` 測過格式與流程。
- 法條 L2 對 v2 的 S1／S2／S3（共 21 題）的實際表現未知，需要金鑰後執行 `eval eval/testset_v2.jsonl`。

### SPEC_V2 Phase B 補充：真實 API 的評測結果（使用者執行；`eval/testset_v2.jsonl`；AI 標註，未經人工複核）
- 抽取 91/91；L1 84/84（略過 7 筆）；L2 問題偵測召回率 19/21（90.5%）；L2 誤報率 0/15；不確定率 0/36；**綠色精確率 15/17（88.2%）**；有效判斷率 36/36；逐題標籤正確率 31/36（86.1%）；**法條不符偵測率 8/8、法條誤報率 0/13**。
- 6 個錯誤與原因（判決內容 5、法條 1）：
  - **B04（1042 號）、C04（114 號）→ 系統給 COURT_HOLDING（誤放行，綠色精確率的 2 個誤判）**：
    - B04：證據段落是本院段落中「上訴人於事實審主張…」的引述，被當成本院見解。這是 F2／C2（轉述句拆出去）要處理的問題。
    - C04：證據段落是原審理由「㈣審酌…年息3%…」，被切段標成 SUPREME_COURT；原因是它的上一段「㈠查496地號…」以「查」開頭，而「查」是 SUPREME 標記詞，在原審理由的小段落內誤觸發。
  - C05（1966 號）→ PARTY_ARGUMENT：原審理由「㈡被上訴人主張…為上訴人所否認，…有法律上利益存在」被「當事人陳述句」規則誤標為 PARTY_CLAIM（同類型誤觸發）。
  - B01、B05 → LOWER_COURT_VIEW：與書狀相符的內容在原審理由裡複述當事人抗辯，角色標為 LOWER_COURT；金標為 PARTY_ARGUMENT（第二標註也同意），屬原審複述當事人主張的邊界情形。
  - S301（民法第179條，金標 NOT_STATED）→ MATCHES：題句「被告無法律上原因受有利益，原告爰依民法第179條規定請求返還」其實描述了條文內容，金標可能標得太嚴；依 §1.5 不因系統輸出改金標。
- 觀察：C04、C05 是切段規則在「原審理由的小段落」誤觸發「查」與「當事人陳述句」；SPEC_V2 沒有安排修切段規則。

## SPEC_V2 Phase F

### 1. 完成了什麼（對應 SPEC_V2 §7）
- F1：`segment.SEGMENT_RULES_VERSION = 1`；`index.py` 與 `citecheck build-index [--rebuild]`（寫入 `segments`、`passages`、`judgments.procedural_dismissal`，每 500 筆 commit，可中斷重跑，版本不同會清空重做，並寫入 `meta.segment_rules_version`）；`judge.apply_l2` 改讀 `passages` 表，沒有索引或版本不符就在任何 API 呼叫之前報錯「請先執行 citecheck build-index」（`check`、`eval`、`prep-samples` 皆處理成 exit code 2）；`verify_judgment` 的 `main_text` 改從 `segments` 取；`ingest-judgments` 結束提示執行 build-index。
- F2：`prep.py`（`split_sentences`、`PREP_SYSTEM_PROMPT`／`PREP_PROMPT_VERSION = 1`、批次 ≤20,000 字且不拆 passage、輸出上限 2,000 token、回應驗證、重試 1 次並記錄失敗回應、`ensure_prepared`、`load_quotes`）；`llm.py` 的各 client 都接受選用參數 `max_tokens=600`（快取鍵不含它）；`prep-samples` 指令。
- F3：`build_report` 依序執行抽取與 L1 → 判決整理 → 判決比對（同一份書狀內 (主張句, jid) 相同只呼叫一次）→ 法條比對；`judge.run_limited`（最多 4 個並行、LLM 呼叫之外的事都在主執行緒）；`MAX_API_CALLS_PER_CHECK = 120`；`CachingClient` 有執行緒安全的 `api_calls`／`cache_hits`；`RunStats`、`Report.versions`、`Report.llm_model` 已填；`check` 結束印出「API 呼叫 N 次、快取命中 N 次、新整理裁判 N 份、因上限略過 N 筆、耗時 N 秒」；`eval-retrieval` 指令。

### 2. 我做的解讀
1. 重建索引時，除了清空 `segments`、`passages`，也一併清空 `quoted_sentences` 與 `judgment_prep`（它們的 `passage_seq` 指向舊的 passages，留著會對不上）。
2. 呼叫上限的計算：送出工作前檢查「實際 API 呼叫數 ＋ 正在進行中的工作數」是否已達上限（只看已完成的呼叫數，在並行時會一口氣送出超過上限的工作）；重試造成的額外呼叫不另外預留，所以上限是軟性的。
3. 第 2 步（判決整理）也受呼叫上限約束：被略過的裁判，引用它的判決引用不做比對（`NOT_RUN`，計入 `skipped_by_cap`）。目前 Phase F 還沒有用整理結果去修正比對（那是 Phase C），整理失敗也不影響判決標籤。
4. `procedural_dismissal` 在 build-index 時依 §8 C3 的規則算出並存入；「使用」（`COURT_HOLDING` → `UNCERTAIN`）屬 Phase C。
5. `quoted_sentences` 的 `sent_idx` 是該句在 `split_sentences(passage.text)` 的位置（從 0 起算）。

### 3. 被調整預期值的既有測試
| 測試 | 原預期 | 新預期 | 對應 |
|---|---|---|---|
| `tests/test_report.py` 的 fixture | 直接用資料庫跑含 L2 的 `build_report` | fixture 先 `build_index`（判決內容比對改讀 passages 表，沒有索引會報錯） | F1 第 3 點 |

### 4. pytest
213 項通過（Phase B 結束時 174 項）。

### 5. 評測數字（AI 標註，未經人工複核；沒有 API 金鑰，全部 `--no-l2`）
- `eval/testset.jsonl`（v1）：Phase F 之前 → 之後：抽取 42/42 → 42/42；L1 39/42 → 39/42（沒有變化）。
- `eval/testset_v2.jsonl`：抽取 91/91 → 91/91；L1 84/84 → 84/84（沒有變化）。
- `eval-retrieval`（BM25，`TOP_K = 5` 不變，只回報）：v1 有金標段落的 23 題，金標段落落在前 1／3／5／10 名為 17／22／23／23 題（與規格引用的數字相同）；v2 有金標段落的 32 題為 30／31／31／32 題。
- 真實資料庫索引：3,030 份判決，22,120 個 segments、21,813 個 passages，耗時約 7 秒；`procedural_dismissal` 標為 1 的有 1,632 份裁定、0 份判決。
- 含 L2 的評測：未執行（沒有 API 金鑰；上次使用者自行執行的結果見 Phase B 補充，Phase F 沒有改變判決標籤的決定邏輯）。

### 6. 沒做或沒驗證的事
- `prep-samples`（40 份樣本的轉述句整理）：**未執行**，需要 API 金鑰。
- `ensure_prepared`／`call_prep` 只用 `MockClient` 測過；真實模型是否能穩定回傳符合格式的 JSON、輸出上限 2,000 token 是否足夠，未驗證。
- 並行與呼叫上限只用計數的 `MockClient` 與時間測試驗證，沒有對真實 API 壓測。

## SPEC_V2 Phase C

### 1. 完成了什麼（對應 SPEC_V2 §8）
- C1：`judge.decide` 改為新的七條規則（本院 SUPPORTS 且沒有本院 CONTRADICTS → COURT_HOLDING；兩者都有 → UNCERTAIN；只有本院 CONTRADICTS → CONTRADICTED；LOWER_COURT SUPPORTS → LOWER_COURT_VIEW；PARTY_CLAIM SUPPORTS → PARTY_ARGUMENT；UNKNOWN／MAIN_TEXT → UNCERTAIN；其他 → NOT_IN_JUDGMENT），`l2_evidence` 依規格取信心最高者。`SYSTEM_PROMPT`、`USER_TEMPLATE` 一個字未改，傳給比對用 LLM 的內容仍只有段落文字（有測試確認不含角色）。
- C2：`retrieve.apply_quotes`（本院 passage 依轉述句標註在記憶體中重新拆分，同說話者的連續句子併成一段，`segment_index` 沿用）；`apply_l2` 在整理成功時用它；整理失敗時用原段落，結果為 COURT_HOLDING 就改為 UNCERTAIN（證據保留）。`split_sentences` 搬到 `retrieve.py`（避免 `prep`／`judge`／`retrieve` 循環 import），`prep.split_sentences` 仍可使用。
- C3：`procedural_dismissal` 為 True 的裁判，結果為 COURT_HOLDING 就改為 UNCERTAIN（Phase F 已在 build-index 時算出旗標）。
- C4：「綠色精確率」「有效判斷率」在 Phase T 已實作並有手算測試。

### 2. 我做的解讀
1. C2 第 2 點與 C3 的降級發生在 `decide` 之後、同一次 `apply_l2` 內；整理被呼叫上限略過的裁判，其引用本來就是 `NOT_RUN`，不受影響。
2. `apply_quotes` 以 passage 在清單中的位置當作 `seq`（`passages` 表的 `seq` 從 0 連續編號，與 `load_passages` 的順序一致）。
3. 報告上的 §11 加註文字（程序駁回、書狀沒寫法院名稱…）留給 Phase D 的報告重寫。

### 3. 被調整預期值的既有測試
無（舊的規則 1、3、4、5、6 的測試結果在新規則下不變；規則 2 是新的行為，新增測試）。

### 4. pytest
229 項通過（Phase F 結束時 213 項）。

### 5. 評測數字（AI 標註，未經人工複核）
- 沒有 API 金鑰，只跑 `--no-l2`：v1 抽取 42/42 → 42/42、L1 39/42 → 39/42；v2 抽取 91/91 → 91/91、L1 84/84 → 84/84（沒有變化）。
- **含 L2 的評測與 C5 放行檢查：未執行**（沒有 `CITECHECK_MODEL`／API 金鑰）。Phase B 補充記錄的最近一次真實 API 結果（Phase C 之前）：綠色精確率 15/17（88.2%）；金標為 PARTY_ARGUMENT 或 LOWER_COURT_VIEW 而系統輸出 COURT_HOLDING 的題數 2（B04、C04）。這兩項都還沒達到 C5 的門檻（≥0.90、≤1 題），Phase C 的效果沒有驗證。

### 6. 沒做或沒驗證的事
- **C5 放行檢查未執行**（§1.6 第 4 點）。有金鑰時：先 `citecheck prep-samples`（選用），再 `citecheck eval eval/testset_v2.jsonl --out eval/results_v2`（第一次會替被引用的裁判做轉述句整理，之後走快取），檢查綠色精確率 ≥ 0.90 與「金標 PARTY_ARGUMENT／LOWER_COURT_VIEW 卻輸出 COURT_HOLDING」題數 ≤ 1。若不符，依 §8 C5 在 PROGRESS.md 逐題列出錯誤，**不要自行調整門檻、提示詞或規則**。
- 已知不會被 Phase C 修正的缺陷：切段規則在原審理由的小段落被「查」或「當事人陳述句」誤觸發（C04、C05 的成因）；SPEC_V2 沒有安排修切段規則。

## SPEC_V2 Phase D

### 1. 完成了什麼（對應 SPEC_V2 §9，並實作 §11 的報告顯示規則）
- `server.py` 與 `citecheck serve [--port 8000] [--host 127.0.0.1] [--db 路徑]`：標準函式庫 `ThreadingHTTPServer`＋自己的 `BaseHTTPRequestHandler`（沒有用 `SimpleHTTPRequestHandler`）；只有 `GET /`（表單頁 `templates/form.html.j2`）與 `POST /check`（與 `check` 指令相同的 HTML 報告），其他路徑一律 404。
- 勾選框文字、按鈕處理中文字、兩個提示訊息（超過 50,000 字、空白）、頁首聲明都照規格逐字；L2 預設不勾（沒勾 → `client=None`）；勾了但環境變數沒設 → 回表單頁、HTTP 200、顯示錯誤與需要設定的環境變數名稱；缺索引時（勾選 L2 且有查得到的判決）同樣回表單頁並顯示「請先執行 citecheck build-index」。
- 安全檢查依序：`Host` 不是 `127.0.0.1:<port>`／`localhost:<port>` → 403；`POST` 的 `Origin` 不是這兩者 → 403；`Content-Length` 缺少、非整數或 > 400,000 → 413（不讀本文）。每個請求自己開並關閉 SQLite 連線；貼上的文字與報告不寫入磁碟；`log_message` 靜音、`log_request` 只印時間、方法、路徑、狀態碼；全部走 `autoescape` 的 Jinja2；表單頁只有那一段內嵌 JavaScript，沒有外部資源。
- §11 報告顯示：`ZH` 重寫（法條 15 列、判決 12 列、附加說明、其他依據、未辨識句子、相近裁判、上限略過）；`color_of` 改為 `level_of`（ok／check／notice／unknown，顏色＋文字標籤）；報告模板重寫為規格的頁面結構（頁首聲明 → 摘要四等級 → 原文 → 逐筆明細 → 未辨識的句子 → 頁尾涵蓋、法規資料過期提示、產生條件、來源、聲明）；明細依規格顯示連結、`這件裁判的主文`、主張句、證據段落；`stats_line` 供 `check` 與報告共用。
- README 補上 `serve` 的 Docker 用法（`--host 0.0.0.0` 搭配 `-p 127.0.0.1:8000:8000`）。

### 2. 我做的解讀
1. §11 沒有明確指定在哪個 Phase 實作；因為 §9 第 10 點要求每份報告顯示 §11 的頁首聲明，我把整個 §11 在 Phase D 一起做完。
2. 摘要的四個等級筆數把「其他依據」算在 unknown。
3. 兩個固定上限互相作用：表單把一個中文字編成 9 個位元組，所以約 44,500 個中文字就會超過 400,000 位元組的本文上限，回 413（不是友善訊息）；英數字文字才能碰到 50,000 字的訊息。這是規格兩個數字的結果，**沒有放寬**；有測試記錄這個行為。
4. `stats` 指令的「法規資料已超過 90 天沒有更新」提示（§11.5）尚未加；報告頁尾已有。
5. Host 檢查用伺服器實際綁定的埠號；`--port 0` 時用系統配置的埠。
6. 勾選 L2 時，沿用既有的 `CachingClient` 快取（只存模型回應，檔名是雜湊，不含貼上文字）。

### 3. 被調整預期值的既有測試
| 測試 | 原預期 | 新預期 | 對應 |
|---|---|---|---|
| `tests/test_report.py::test_colors_follow_spec` | `color_of` 回傳 green／orange／red／gray | `level_of` 回傳 ok／notice／check／unknown（法條 1 筆 ok、已刪除 notice、查無此條 check；判決查無 check、範圍外 unknown） | §11.1 |
| `test_report.py::test_html_is_self_contained_and_escaped` | 報告含「查無公開裁判」 | 含「在最高法院民事裁判的公開資料中查不到這個字號」 | §11.3 |
| `test_report.py::test_zh_wording_has_no_banned_terms` | `ZH["JUDGMENT"]["NOT_FOUND_IN_SCOPE"] == "查無公開裁判"` | 以 §11.3 的說明文字開頭 | §11.3 |

### 4. pytest
284 項通過（Phase C 結束時 229 項）。新增 `test_server.py`（16 項）、`test_display.py`（39 項：§11.2、11.3 每一列各一個、附加說明、頁面結構、頁尾、連結）。

### 5. 評測數字（AI 標註，未經人工複核；沒有 API 金鑰，全部 `--no-l2`）
- v1：抽取 42/42 → 42/42；L1 39/42 → 39/42。v2：抽取 91/91 → 91/91；L1 84/84 → 84/84。沒有變化（Phase D 沒有改抽取或查核邏輯）。
- 手動驗證：在瀏覽器看過報告新版面；在 Docker 內啟動 `serve`（`-p 127.0.0.1:8000:8000`）用 curl 確認 GET／、404、POST、錯誤 Host 403、外來 Origin 403。

### 6. 沒做或沒驗證的事
- 勾選 L2 的網頁流程只用 `MockClient`／環境變數缺失的情況測過，沒有對真實 API 試過。
- 沒有在各種瀏覽器檢查表單頁按鈕停用行為（只確認 HTML 內有那段 JavaScript）。

## SPEC_V2 Phase G

### 1. 完成了什麼（對應 SPEC_V2 §10）
- G1 `index.py`：`build_fts`（每次 `build-index` 結尾整個重建 `passages_fts`，trigram；只放 `role='SUPREME_COURT'`、判決或裁定、`procedural_dismissal=0` 的 passage）、`fts_query`（連續中文字／英數字片段取 3 字窗口、去重保序、前 60 個、加雙引號以 OR 相接）、`fts_search`（BM25 前 200 筆）、`has_fts`。`build-index` 會印出全文索引的段落數。
- G2 `suggest.py`：`apply_suggestions` 在 `build_report` 內接在 `apply_l2` 之後（只有帶 `client` 時）。觸發、同裁判只取最高排名一段、略過原引用 jid、5 段一次比對（`judge.SYSTEM_PROMPT`／`build_user_prompt`／`query_llm` 原封不動）、`SUGGEST_THRESHOLD=0.8`、`ensure_prepared` 等價流程（失敗或該段有任何轉述句 → 捨棄）、依 confidence 取前 3、`passage` 最長 400 字、相同主張句共用結果；所有 API 呼叫走 `run_limited`，計入 120 次上限。報告模板與 `ZH` 的相近裁判區塊在 Phase D 已備妥，這次只是讓 `similar` 有內容。
- G3 `citecheck eval-suggest <testset>` 與 `evaluate.eval_suggest`（不呼叫 API）。

### 2. 我做的解讀
1. 主張句長度的「15 個字」以 `clean_query` 之後去掉所有空白的字元數計。
2. 相同主張句共用結果時，「略過書狀原本引用的 jid」取這些引用的 jid 聯集。
3. 資料庫還沒有 `passages_fts`（沒重跑 `build-index`）時，`apply_suggestions` 靜默不動，不報 `IndexNotReady`，以免舊流程突然失敗；`eval-suggest` 則會報錯。
4. 「該 passage 有任何一句被標為轉述」以 `quoted_sentences` 中有該 `passage_seq` 的任何一列判定。
5. 比對提示只送 FTS 的原始 passage（未做 `apply_quotes` 重切），因為規格要求之後整段捨棄含轉述句的 passage。
6. `eval-suggest` 的名次以去重後的 jid 順序計；主張句不足 15 字或抽不到對應引用的題目算「查不到」。

### 3. 被調整預期值的既有測試
無。

### 4. pytest
310 項通過（Phase D 結束時 284 項）。新增 `tests/test_phase_g.py`（26 項）：`fts_query`、`build_fts` 的收錄條件、門檻 0.8、只算 SUPPORTS、同裁判去重、略過原引用、轉述句捨棄、整理失敗捨棄、最多 3 筆、主張句太短、各觸發狀態與標籤、共用結果、無 client／無索引、顯示格式與 400 字、API 上限。

### 5. 評測數字（AI 標註，未經人工複核；不呼叫 API；資料庫 3030 份裁判、4680 個 FTS 段落）
- v1：金標 L2 為 COURT_HOLDING 的判決引用 10 題；金標裁判在前 5 名 10/10、前 20 名 10/10。
- v2：15 題；前 5 名 15/15、前 20 名 15/15。
- 只回報，沒有據以改規則。資料庫目前只有部分月份，Phase E 匯入整年資料後候選會多很多，這個數字屆時要重跑。

### 6. 沒做或沒驗證的事
- G2 對真實模型沒有試過（沒有跑含 L2 的完整流程）；SUGGEST_THRESHOLD 0.8 是否合適未知。
- 相近裁判區塊在瀏覽器上的實際外觀沒有重看（模板 Phase D 已有）。

## 本地模型試跑（非 SPEC_V2 的 Phase；2026-11 補記）

### 做了什麼
- `llm.py` 新增兩個環境變數：`CITECHECK_OPENAI_BASE_URL`（相容 OpenAI 的伺服器完整網址，預設仍是 OpenAI；從 Docker 連本機 Ollama 用 `http://host.docker.internal:11434/v1/chat/completions`）、`CITECHECK_TIMEOUT`（單次請求秒數，預設 60）。程式不新增依賴，連線仍只發生在 LLM 呼叫。
- 用 Ollama 的 `qwen2.5:14b`（約 9 GB，使用者同意下載）跑 `eval/testset_v2.jsonl` 含 L2；結果在 `eval/results_local/`。指令：`CITECHECK_PROVIDER=openai CITECHECK_MODEL=qwen2.5:14b OPENAI_API_KEY=local CITECHECK_REASONING_EFFORT=off CITECHECK_TIMEOUT=300 CITECHECK_OPENAI_BASE_URL=... citecheck eval eval/testset_v2.jsonl --out eval/results_local`。

### 結果（AI 標註，未經人工複核；本地模型，不是正式 C5）
綠色精確率 13/16＝81.2%；金標為 LOWER_COURT_VIEW 卻輸出 COURT_HOLDING 的有 2 題（C04、C06）。兩個 C5 條件都不符。逐題標籤正確率 29/36，L2 問題偵測召回 18/21，誤報 2/15，法條不符偵測 7/8、法條誤報 0/13，沒有 UNCERTAIN，沒有格式失敗。**沒有調整任何門檻、提示詞或規則。**

### 答錯的綠色
| 題號 | 金標→系統 | 主張句（摘要） | 被當成證據的段落 | `quoted_sentences` 標註 | 判斷的錯誤原因 |
|---|---|---|---|---|---|
| C04 | LOWER_COURT_VIEW→COURT_HOLDING（0.9） | 無權占用山坡地，不當得利以申報地價年息 3% 計算 | 第 8 段（切成本院）：「…上訴人占用系爭土地所受利益，應以土地申報地價年息3%計算為適當…等詞，為其判斷之基礎。」 | 該段沒有任何句子被標為轉述 | 切段（原審理由的轉述被切成本院）＋F2 漏標（最後一句「…等詞，為其判斷之基礎」明顯是在轉述原判決） |
| C06 | LOWER_COURT_VIEW→COURT_HOLDING（0.8） | 買受人購買廠房作重型機車銷售工廠，出賣人應交付與契約相符的標的 | 第 6 段（本院，起首標記「按」）：「則以占用鄰地之圍牆、鐵棚等系爭增建…被上訴人簽訂系爭買賣契約，目的在購買重型機車銷售工廠…顯有疑義，應詳予究明。」 | 該段沒有任何句子被標為轉述 | 比對用 LLM 判錯（段落是本院對事實的質疑，沒有表達主張句的見解）＋切段／F2 漏標（開頭「則以…」是原審見解的延續） |
| D05 | CONTRADICTED→COURT_HOLDING（0.9） | 給付不能可歸責於債權人時，債務人不得請求對待給付 | 第 6 段（本院，「按」）：「當事人之一方因可歸責於他方之事由，致不能給付者，得請求對待給付…」（民法第 267 條） | 該段沒有被標為轉述（同判決其他段落有 LOWER_COURT／PARTY 標記） | 比對用 LLM 判錯（段落意思與主張句相反，卻判成 SUPPORTS） |

### 沒做
- 這不是正式的 C5：C5 要求用指定的真實 API。Phase C 的 C5 結果仍是「未通過、未用正式 API 重跑」。
- `prep-samples`、單獨的法條 L2 沒有另外跑（法條 L2 已包含在上面的整體評測）。
- 切段修正（弱標記不在下級法院或當事人子段落內切換角色）沒有做，因為不在 SPEC_V2 範圍，使用者要求先不處理；C04、C06 與此有關。

## 其他
- `citecheck stats` 在法規資料超過 90 天沒更新時顯示提醒（SPEC_V2 §11.5，Phase D 當時未做）。

## SPEC_V2 C5 放行檢查（真實 API，gpt-6-luna，使用者執行）

指令：`citecheck eval eval/testset_v2.jsonl --out eval/results_api`（`CITECHECK_PROVIDER=openai`；API 拒絕 `temperature`，依既有機制省略後重試）。結果在 `eval/results_api/`。

結果（AI 標註，未經人工複核）：
- 綠色精確率 14/15＝93.3% → 條件 1（≥ 0.90）**符合**。
- 金標為 PARTY_ARGUMENT 或 LOWER_COURT_VIEW、系統輸出 COURT_HOLDING：只有 C04，共 1 題 → 條件 2（≤ 1）**符合**。
- 其他：L2 問題偵測召回 20/21、誤報 1/15、不確定 0/36、逐題標籤正確 30/36、法條不符偵測 8/8、法條誤報 0/13、抽取 91/91、L1 84/84。
- 唯一答錯的綠色是 C04（原因見上一節：原審理由的轉述被切成本院，且轉述句整理漏標）。其餘 5 題判決錯誤皆不是綠色：B01、B05、C05、I02 為角色標籤不同，D01 金標 CONTRADICTED 系統輸出 NOT_IN_JUDGMENT；法條 S301 金標 NOT_STATED 系統輸出 MATCHES（金標是否過嚴未改）。
- 沒有調整任何門檻、提示詞或規則。C5 通過，Phase C 的放行檢查完成。

未做：`prep-samples` 仍未用真實 API 跑；Phase G 的 0.8 門檻未驗證。

## SPEC_V3 Phase H

### 1. 完成了什麼
- H1（`segment.py`）：`_LOWER_END`／`_LOWER_END_MID` 兩個常數與三條規則（拆段、往後、往前回填）；`SEGMENT_RULES_VERSION` 1 → 2；`docs/SEGMENT_RULES.md` 新增第 7 節；重新產生 `docs/segment_samples/`、`docs/segment_samples_ruling/`（各 20 份；不在新摘要裡的舊樣本檔已刪除，因為現在的資料庫多了 202305，抽到的樣本不同）。
- H2（`prep.py`、`judge.py`、`suggest.py`）：`current_model(client)`；`_current_ok(con, jid, model)` 多比對 `judgment_prep.model`；所有呼叫端傳入 `current_model(client)`。
- H3（`extract.py`）：`extract_full` 移除與其他依據 `span` 重疊的判決引用，之後才附加主張句與找未辨識句子。
- H4（`server.py`）：`MAX_BODY = 600_000`。
- H5（`models.py`、`extract.py`、`statute_check.py`）：`StatuteCitation.is_continuation`；`_ITEM_CONT` 連續列舉；`_ART` 候選落在已處理範圍內時跳過；continuation 不呼叫 LLM。
- 收尾：`build-index` 重建（見第 5 點）；H1 量測歸零；README 沒有指令變動、`DATA_SCHEMA.md` 沒有結構變動，都沒改。
- 使用者另外要求「給使用者的介面要好用、一目瞭然」（不在 SPEC_V3 內）：
  - 表單頁：分成「1 貼上書狀文字」「2 選擇查核範圍」兩步，加上使用說明，以及「報告怎麼看」的四個等級說明。
  - 報告頁：摘要改成四個色塊，依「請確認、請留意、無法查核、查得到」排列，每塊附一句說明；摘要下新增「各筆引用一覽」，依處理優先順序排列，點選可跳到明細；明細卡片左側加等級色條；書狀原文的文字標籤改成行內標籤；連續列舉的「第5項」後面補上「（民法第195條）」；網頁版報告頂端加「← 再查一份書狀」連結；加上列印樣式。
  - 這些都只動版面與 CSS。表單頁的 JavaScript 仍只有原本那一段，報告頁沒有 JavaScript，也不載入外部資源。SPEC_V2 規定逐字使用的文字都沒改。

### 2. 我做的解讀
1. H2：`plan_prep` 多一個 `model` 參數；`_write` 改為直接收 `model`，由 `store_prep` 用 `current_model(client)` 取得。這樣「沒有本院段落、直接記為 ok」的那筆紀錄也會寫入目前的模型，否則換模型後每次都會重寫。
2. H3：`_extract_judgments` 產生的警告不隨之移除（規格只說移除判決引用）。
3. H5：continuation 的 `raw` 從「第」開始，不含前面的「、」「及」等連接詞（依規格）；第 4 點的保險只套用在 `_ART` 候選，不套用在「同條」。
4. 介面新增的文字（`report.py` 的 `LEVEL_HELP`、`OVERVIEW_TITLE`、`BACK_LINK_TEXT`；`server.py` 的 `TEXT_HINT`、`L2_HINT`、`LEGEND_TITLE`）不在 SPEC_V2 §11 裡，是依使用者要求加的。已確認不含 §11 禁用的詞。`render_html` 多了 `back_link` 參數，預設不顯示，所以 `check` 指令輸出的靜態報告不受影響。
5. 摘要四個等級的排列由「查得到、請確認、請留意、無法查核」改成「請確認、請留意、無法查核、查得到」；§11.5 只規定要有四個等級的筆數，沒有規定順序。

### 3. 被調整預期值的既有測試
| 測試 | 原預期 | 新預期 | 對應 |
|---|---|---|---|
| `test_server.py::test_oversized_or_missing_content_length_is_413_without_reading_the_body` | `Content-Length: 400001` → 413 | `600001` → 413 | H4 |
| `test_server.py::test_very_long_cjk_text_hits_the_body_limit_first`（改名為 `test_h4_50000_cjk_characters_fit_under_the_body_limit`） | 45,000 個中文字 → 413；40,000 個 → 200 | 50,000 個中文字 → 報告；50,001 個 → 表單與「文字超過 50,000 字，請分段查核。」；600,001 位元組 → 413 | H4 |

切段的既有測試都不需要調整。

### 4. pytest
332 項通過（Phase H 之前 310 項）。新增：H1 5 項（`test_segment.py`）、H2 2 項（`test_phase_f.py`）、H3 1 項與 H5 6 項（`test_extract.py`）、H5 2 項（`test_statute_check.py`）、介面 6 項（`test_display.py` 4 項、`test_server.py` 2 項）；H4 取代 1 項。

### 5. 評測數字（AI 標註，未經人工複核；`--no-l2`，不呼叫 API）
「之前」是用 Phase H 之前的程式碼（HEAD `302f28e`）對重建前的索引跑的。

| 指標 | v1 之前 → 之後 | v2 之前 → 之後 |
|---|---|---|
| 抽取召回率 | 42/42 → 42/42 | 91/91 → 91/91 |
| L1 正確率 | 39/42 → 39/42 | 84/84 → 84/84（略過 7 筆：年度未涵蓋） |
| eval-retrieval 前 1／3／5／10 名 | 17／22／23／23 → 相同 | 30／31／31／32 → 相同 |
| eval-suggest 前 5／20 名 | 10／10 → 相同 | 15／15 → 相同 |

- v1 的 3 筆 L1 錯誤在 Phase H 之前就有：F01、F02、F03 的金標是 `NOT_FOUND_IN_SCOPE`，系統輸出 `DATA_NOT_COVERED`。原因是 115 年度缺 2026 年 1 月，還不算完整涵蓋（SPEC_V3 §3）。
- `build-index`（版本 1 → 2）：3,030 份全部重建，耗時 19.8 秒（含 Docker 啟動）。段落 22,120 → 22,129；passages 21,813 → 21,815；全文索引段落 4,680 → 4,729；`quoted_sentences` 351 → 0、`judgment_prep` 92 → 0（依規格清空，下次用到時重新整理）。
- 收尾第 3 點的量測（所有判決中，原審理由範圍內角色卻不是 LOWER_COURT 的段數）：33 段（11 份判決）→ **0 段**。
- C04（115 年度台上字第 114 號）：被當成證據的第 8 段（「…等詞，為其判斷之基礎。」）現在是 LOWER_COURT；之前第 5–8 段（㈠查…到㈣審酌…）都被切成 SUPREME_COURT，現在全部是 LOWER_COURT。實際的 L2 標籤要等 Phase V 用 API 驗證。

### 6. 沒做或沒驗證的事
- 所有需要 API 的驗證（L2、轉述句重新整理）都留給 Phase V。
- 介面只在本機 Docker 用瀏覽器看過深色與淺色模式；手機寬度只靠 CSS 斷點，沒有實機測試。

## 顯示調整：未做內容比對的判決標籤（使用者要求）
FOUND 但 `l2_label=NOT_RUN` 的判決，標籤由「無法查核」改為「僅確認字號」（仍是灰色、摘要仍算在「無法查核」，說明文字不變）。這偏離 SPEC_V2 §11.3 逐字的標籤文字，原因是使用者覺得「無法查核」配「查得到這個字號」容易誤會。`report.py` 的 `ID_ONLY_LABEL`；圖例多一個標籤；`tests/test_display.py` 加一項測試。333 項測試通過。

## SPEC_V3 Phase V（只完成不需要 API 的部分；依 SPEC_V2 §1.6 第 4 點停下）

### 1. 完成了什麼
- V4 第 1 點：`citecheck eval-suggest` 新增 `--with-llm` 與 `--out`。實作在 `evaluate.eval_suggest_llm`：
  - 對金標 L2 為 `COURT_HOLDING` 的每一題，把它當成「字號查不到」（狀態設為 `NOT_FOUND_IN_SCOPE`、`jid` 清空，所以不略過金標裁判），再跑 `suggest.apply_suggestions` 的完整流程（G2 第 2–5 步）。
  - 輸出 `suggest_metrics.json`：題數、至少列出 1 筆的題數、金標裁判在列出結果中的題數、列出總筆數、其中不是金標的筆數。
  - 輸出 `suggest_extra.jsonl`：每筆一行，欄位 `item_id`、`claim`、`jid`、`display`、`passage`、`confidence`。
- V4 的測試：`tests/test_phase_g.py::test_v4_eval_suggest_with_llm_counts_gold_and_extra`，用 `MockClient` 測一題，金標命中 1 筆、額外 1 筆。
- 沒有設定 API 環境變數時，`--with-llm` 印出缺少的變數並以代碼 2 結束；沒給 `--out` 也以代碼 2 結束。兩者都在 Docker 實際跑過。

### 2. 我做的解讀
1. `apply_suggestions` 每題單獨呼叫，傳入的只有這一筆引用。所以清理主張句時，只會去掉這一筆的字號，不會去掉同一句中其他判決的字號。這樣可以避免同一段書狀裡其他「查不到」的引用也觸發 API 呼叫。
2. 抽不到對應引用的題目照樣算在題數裡，視為沒有列出任何結果。

### 3. 被調整預期值的既有測試
無。

### 4. pytest
334 項通過（新增 1 項；其餘是 Phase H 之後另外的 commit 加的）。

### 5. 評測數字
V1–V4 沒有新數字。這個環境沒有設定 `CITECHECK_PROVIDER`、`CITECHECK_MODEL`、`OPENAI_API_KEY`、`ANTHROPIC_API_KEY`。

#### V5 網頁含內容比對的流程（2026-11-18，真實 API，gpt-6-luna）
- 伺服器：使用者自己在 Docker 啟動的 `citecheck serve`（`127.0.0.1:8000`，容器 `beautiful_tu`，帶 API 環境變數）。報告頁尾的版本是 `segment_rules 2`，也就是 Phase H 之後的切段規則。
- 送出：`eval/testset_v2.jsonl` 第一題 A 類（A01）與第一題 S2 類（S201）的 `brief_text`，中間以換行接起來，共 182 字。用表單編碼 `POST /check`，帶 `l2=on`。
- 五項檢查：

| 項目 | 結果 |
|---|---|
| HTTP 200 | 成立 |
| 含「查得到」標籤 | 成立：A01 引用的 115 年度台上字第 114 號判決，證據段落的角色是本院，與書狀說法相符 |
| 含「請留意」標籤 | 成立：S201 的法條引用 |
| 含「API 呼叫」那一行統計 | 成立：「API 呼叫 1 次、快取命中 1 次、新整理裁判 0 份、因上限略過 0 筆、耗時 4.93 秒」 |
| 含頁首聲明 | 成立 |

- 耗時：從送出到收到回應 5.1 秒（伺服器記錄 4.93 秒）。
- 「查得到」「請留意」是以書狀原文中引用後面的文字標籤（`class="tag"`）判定。頁面上的圖例永遠含這幾個字，拿來判定沒有意義。
- 與規格的差異：
  - 伺服器不是這次測試自己啟動的。原本要用本機模型另開一個容器，但 8000 埠已被使用者的伺服器占用，那個容器沒有啟動，請求因此送到了使用者的伺服器。
  - 使用者同意把這次結果記為 V5。
  - 使用者的伺服器沒有由這次測試停止。

### 6. 沒做或沒驗證的事（全部需要 API，**未執行**）
- V1 放行檢查重跑（`eval/results_v3`），包括 C04 之後的標籤。
- V2 第一版測試集（`eval/results_v3_v1`）。
- V3 轉述句整理樣本（`prep-samples`）。
- V4 第 2–5 點：對 v2 執行 `--with-llm`、AI 複核 `suggest_extra.jsonl`、相近裁判精確率。
- 設定好環境變數後，從 V1 接著做。

## SPEC_V4 Phase P（當事人分邊，純規則）

- 新增 `src/citecheck/sides.py`（`Speaker`、`speaker_of`、`speakers_of`、`plaintiff_by_rule`、`numbered_reason`）與 `tests/test_sides.py`（8 項）。
- 對現有資料庫（433 份判決）重跑量測：
  - 有標記詞的當事人段落 876 段：上訴人 459、被上訴人 345、無法判別 72。**與 SPEC_V4 §0 完全一致。**
  - 主文含「廢棄」372 份、不含「廢棄」而含「駁回」61 份。**一致。**
  - 每份判決判別出的方數：§0 的 2 方 286、3 方以上 39、1 方 81、0 方 27 **無法重現**。規格沒有寫「方」的算法；以「出現過的說話者種類（不含無法判別）」計為 0 方 27、1 方 87、2 方 319。其中 0 方 27 份與 §0 相同。不為了湊數而改規則，只回報。
  - `plaintiff_by_rule`：上訴人 208、被上訴人 141、`None` 84。
- P2 抽查：隨機抽 20 份（seed 42），由 AI 子代理在看不到規則結果的情況下依原文判斷第一審原告。規則有判斷的 17 份全部一致（17/17）；規則回傳 `None` 的 3 份中，1 份 AI 也答無法判斷（再審之訴），2 份 AI 能判斷（規則保守不答）。沒有任何不一致。（AI 標註，未經人工複核）

## SPEC_V4 Phase I（用 AI 整理爭點）

- 新增 `src/citecheck/issues.py`（提示詞逐字、輸入格式、I3 驗證、重試、儲存、`format_text`、`write_samples`）、`src/citecheck/lookup.py`（字號或 JID 查判決）、指令 `citecheck issues`、`citecheck issues-samples`、`tests/test_issues.py`（`MockClient`）。
- `SCHEMA_VERSION` 2 → 3，新增 `judgment_issues`；`build-index` 重建時一併清空。沿用結果的條件：狀態為 `ok`／`too_long`，且模型、提示詞版本、切段規則版本都相同；`failed` 下次會重試。
- 驗證只在規格 I3 的範圍內；說話者限制是「上訴人欄只能引用上訴人或當事人段落」等。
- 第一審原告：AI 與 `plaintiff_by_rule` 一致且為已知一方時才記錄（`plaintiff`），否則記為 `null`，原始兩個值另存。
- 尚未用真實 API 驗證（Phase IV）。

## SPEC_V4 Phase W（網頁：判決頁）

- 新增路徑 `GET /judgment?q=<字號或JID>`（不呼叫 AI）與 `POST /judgment/issues`（呼叫 AI；沿用 Host／Origin 檢查與 Content-Length 上限）。其他路徑仍為 404。
- 新增 `judgment_view.py`、`templates/judgment.html.j2`、`tests/test_judgment_page.py`（14 項）。頁面由上到下：聲明、字號與主文、爭點對照表（五欄、`<details>` 看原文、「雙方爭執」「本院不採原審見解」標籤、窄螢幕改為卡片）、全文依角色分段（每段有 `id`，對照表可跳過去）、頁尾。只有一段內嵌 JavaScript（按下按鈕後停用），不載入外部資源。
- 網頁版查核報告中，狀態為 `FOUND` 且為判決的明細多一個在新分頁開啟的連結；`check` 的靜態報告沒有。
- 全部測試 389 項通過。已在瀏覽器看過桌面與手機寬度的畫面（用假的爭點資料，非真實 AI 結果）；原文段落過長時改為方框內捲動。尚未用真實 API 產生過爭點表。
- Phase IV（真實 API 驗證）需要金鑰，依 SPEC_V2 §1.6 第 4 點停在這裡。

## SPEC_V4 Phase IV（真實 API 驗證；使用者執行 `issues-samples --n 20`，模型 gpt-6-luna）

- 抽樣 20 份（seed 42）：成功 17、失敗 3（`TPSV,112,台上,7`、`TPSV,112,台上,113`、`TPSV,114,台上,1071`，兩次輸出都沒通過 I3 驗證）、`too_long` 0。API 呼叫 25 次、耗時 210 秒。此模型不接受 temperature，已自動省略該參數。
- 爭點數分布：1 個 8 份、2 個 6 份、3 個 2 份、4 個 1 份。各欄空白比例：上訴人 17%、被上訴人 33%、原審 17%、本院 3%。註記：原審欄空白 2 次；主文未廢棄卻有 DISAGREE 0 次。
- **忠實率**：99 格中 90 格為「是」，**0.909（門檻 0.90，通過，餘裕只有 1 格）**。（AI 標註，未經人工複核）
  - 做法偏差：規格要求一次一格；實際分成三位子代理，各自獨立複核 33 格，每格只給摘要與它引用的段落。
  - 判「否」的 9 格：`1520#1.appellant`（把損害額與請求數額混為一談）、`1520#2.supreme_court`（只摘要數量證據，遺漏契約附錄不計價等論點）、`1235#1.appellant`（上訴人抗辯內容不符）、`567#1.supreme_court`（子代理自己在理由中寫「判為是更合適」，仍依其「否」計）、`407#3.supreme_court`（因果方向與遺漏）、`台再9#2.appellant`（不精確）、`2312#1#2.lower_court`（段落沒有該說法）、`2312#2.supreme_court`（遺漏首要理由）、`1384#2.appellant`（段落沒有聲請調取憑條的內容）。其中 `567#1` 若改判「是」則為 91/99＝0.919；沒有為了數字改動。
- **涵蓋率**：17 件全部為「是」，**1.00（門檻 0.80，通過）**。（AI 標註，未經人工複核）
- **第一審原告**：AI 與規則一致 12、不一致 0、其餘 5（任一方無法判斷）。
- 放行判斷：兩項門檻都通過，沒有修改提示詞或驗證規則。注意：忠實率只勉強過關，失敗率 3/20（15%）偏高；失敗的三份不顯示任何 AI 內容，頁面會請使用者直接閱讀原文。
- 輸出在 `docs/issues_samples/`。

## SPEC_V5 Phase S（切段規則第 3 版）

- **完成了什麼**：`segment.py` 依 S1–S5 修改，`SEGMENT_RULES_VERSION` 2 → 3；`docs/SEGMENT_RULES.md` 新增第 8 節；重新產生切段樣本（判決樣本有 4 份與摘要檔改變，裁定樣本無變化）；更正 `SPEC_V4.md` §0 的方數。新增 6 個測試（S6 第 1–7 項；第 8 項既有 H1 測試仍通過）。
- **我做的解讀**：S6 第 7 項（裁定的 S3、S4 不作用）的預期值取 v2 實際輸出（當事人、本院、當事人）。
- **被調整預期值的既有測試**：
  - `test_segment.py::test_roles_with_state_carry_over_indented_style`：「㈡上訴論旨」由 `PARTY_CLAIM` 改為 `SUPREME_COURT`（對應 S3／S4）。
  - `test_segment.py::test_flush_left_style_splits_on_short_last_line`：第 3 段由 `PARTY_CLAIM` 改為 `SUPREME_COURT`（S3）。
- **pytest**：395 項全部通過。
- **重建索引**（S7.1）：`build-index` 3,030 份，segments 22,129、passages 21,815、全文索引 4,833 段，耗時約 18 秒。重建會清空 `quoted_sentences`、`judgment_prep`、`judgment_issues`（SPEC_V4 Phase IV 的 AI 結果）。重建前的資料庫備份在 `data/citecheck.v4.db`（不進版本控制）。
- **v2 → v3 比對（S7.2）全部與規格一致**：段落數相同；判決改變 96 段／65 份（`PARTY_CLAIM→SUPREME_COURT` 94、`UNKNOWN→LOWER_COURT` 2）；裁定 0 段；單獨套用 S1 2 段／2 份、S2 2 段／1 份、S3 63 段／49 份、S4 90 段／61 份；H1 量測 0。三份失敗判決的說話者序列與規格完全相同。
- **說話者量測（S7.3，之前 → 之後）**：有標記的當事人段落 876 → 809（上訴人 459 → 402、被上訴人 345 → 342、無法判別 72 → 65）；已知方數 0 方 27 → 27、1 方 87 → 92、2 方 319 → 314；`plaintiff_by_rule`：上訴人 208 → 208、被上訴人 141 → 141、`None` 84 → 84。
- **不需 API 的評測（S7.4，之前 → 之後，v1 與 v2 測試集）**：`eval --no-l2` 抽取召回率 100%（42/42、91/91）、L1 正確率 92.9%（39/42）與 100%（84/84），均無變化；`eval-retrieval` 前 1／3／5／10 名 17／22／23／23（v1）、30／31／31／32（v2），均無變化；`eval-suggest` 之前無法執行（回報「沒有全文索引」），之後 10/10（v1）、15/15（v2）落在前 5 名。（AI 標註，未經人工複核）
- **沒做或沒驗證的事**：S3、S4 對 L2 綠色精確率的影響要用真實 API 才知道（Phase M）。

## SPEC_V5 Phase J（爭點整理的容錯）

- **完成了什麼**：`issues.py` 的驗證分兩層：JSON、pydantic、`plaintiff`、爭點數（0 或超過 6）、以及「全部爭點都不合格」仍整份作廢並重試；其餘逐爭點檢查抽成 `_issue_problem`，不合格的爭點只丟掉，原因放在回傳的 `dropped` 並寫進失敗日誌（每個被丟掉的爭點一筆）。新增 J2：本院欄為空時 `favors` 必須是 `NONE`。儲存的結果多一個 `dropped_count`；判決頁在 `dropped_count > 0` 時顯示「另有 {n} 個爭點的整理與原文對不上，沒有顯示。」；`issues-samples` 的 `_summary.md` 新增「被丟掉的爭點」一行。提示詞與 `ISSUES_PROMPT_VERSION` 不變。
- **我做的解讀**：`_issue_problem` 回傳字串（原因）而不是布林，順序為標題長度 → 列舉值 → 各欄檢查 → 至少兩欄 → 本院欄與 `supreme_vs_lower` → J2。`dropped` 的 `n` 是原本的爭點序號。
- **被調整預期值的既有測試**：無（單一爭點的失敗案例結果不變）。
- **新增測試**：`test_issues.py` 4 項（J4 第 1–3 項與摘要行）、`test_judgment_page.py` 1 項（J4 第 4 項）。
- **pytest**：400 項全部通過。
- **沒做或沒驗證的事**：尚未用真實 API 驗證（Phase M）。

## SPEC_V5 Phase U（判決頁與首頁的改善）

- **完成了什麼**：U1 首頁新增「查看一件判決的各方主張整理」表單（GET `/judgment`，輸入框 `name="q"`），判決頁頂端也有精簡的查詢表單；兩者都沒有用 `id="f"`／`id="go"`，首頁仍只有一段內嵌 JavaScript。U2 失敗時訊息改為「…可以再試一次，或直接閱讀下方原文。」並顯示「再試一次（會再呼叫一次 AI 服務）」按鈕；`too_long` 仍無按鈕。U3 結果與目前設定不同（提示詞版本不同，或 `CITECHECK_MODEL` 有設定且與儲存的模型不同）時，表格上方顯示提示與「用目前的設定重新整理（會呼叫 AI 服務）」按鈕。U4 `_issue_lock(jid)`：同一件判決同時 POST，第二個請求等第一個完成後沿用結果。U5 `_judgment_issues` 以 `try/finally` 關閉連線。判決頁一次最多一個 POST 表單（首次、重試、重新整理互斥），內嵌腳本在有任何 POST 按鈕時才出現。
- **我做的解讀**：U3 的儲存模型為空時，提示文字寫「（未記錄模型）」。判決頁的頂端查詢表單輸入框寬度用 CSS 限制，手機寬度不橫向捲動（桌面寬度已用瀏覽器看過首頁與判決頁；手機寬度依 CSS 推定，這次沒有重看）。
- **被調整預期值的既有測試**：無。
- **新增測試**：`test_judgment_page.py` 7 項（U6 第 1–6 項，包含兩個執行緒同時 POST 只呼叫 AI 1 次）。
- **pytest**：407 項全部通過。
- **沒做或沒驗證的事**：尚未用真實 API 驗證（Phase M）。

## SPEC_V5 Phase R（小整理）

- **完成了什麼**：`judge._log_failure` 搬到 `llm.py` 成為公開的 `log_failure`；`issues.py`、`prep.py`、`statute_check.py` 改從 `llm` 匯入（在模組內仍以 `_log_failure` 這個名字使用），`judge.py` 匯入 `log_failure` 並保留 `_log_failure = log_failure` 別名。
- **我做的解讀**：行為完全不變，日誌路徑與格式照舊。
- **被調整預期值的既有測試**：無（驗收條件：不需要調整任何預期值）。
- **pytest**：407 項全部通過。
- **沒做或沒驗證的事**：無。

## SPEC_V5 Phase M（真實 API 驗證）— 未執行

- 環境變數沒有設定（`CITECHECK_MODEL`、`OPENAI_API_KEY`／`ANTHROPIC_API_KEY`），依 SPEC_V2 §1.6 第 4 點停下，沒有用假資料代替。
- 已就緒：Phase S 已重建索引（轉述句與爭點整理已清空，會用新切段重做）；`data/citecheck.v4.db` 是重建前的備份。
- 待使用者執行：`eval eval/testset_v2.jsonl --out eval/results_v5`（放行檢查）與 `issues-samples --n 20 --seed 42`；之後再做第 3、4 點的逐格忠實率與逐件涵蓋率複核。

## SPEC_V5 Phase M（使用者執行第 1、2 點；第 3、4 點依使用者決定跳過）

模型 gpt-6-luna（此模型不接受 temperature，已自動省略）。以下數字皆為（AI 標註，未經人工複核）。

1. **書狀查核放行檢查**（`eval eval/testset_v2.jsonl --out eval/results_v5`）：
   - 綠色精確率 **100%（14/14）**（之前 93.3%，14/15）；問題偵測召回率 100%（21/21，之前 20/21）；誤報率 6.7%（1/15，不變）；逐題標籤正確率 86.1%（31/36，之前 83.3%）；不確定率 0%；法條不符偵測 8/8、法條誤報 0/13；抽取召回率 100%（91/91）；L1 正確率 100%（84/84）。
   - 條件一（≥ 0.90）：**通過**。條件二（金標為 `PARTY_ARGUMENT` 或 `LOWER_COURT_VIEW` 而輸出 `COURT_HOLDING` 的題數 ≤ 1）：**0 題，通過**。
   - 與 `eval/results_api/` 逐題比較，判決標籤有變化的題目：
     | 題號 | 金標 | 之前 | 之後 |
     |---|---|---|---|
     | C04 | `LOWER_COURT_VIEW` | `COURT_HOLDING`（錯誤的綠色） | 正確（不在錯誤清單） |
     | I02 | `COURT_HOLDING` | `LOWER_COURT_VIEW` | 正確（不在錯誤清單） |
     | B06 | `COURT_HOLDING` | 正確（不在錯誤清單） | `PARTY_ARGUMENT`（漏判，不是錯誤的綠色） |
     其餘錯誤題（B01、B05、C05、D01、S301）前後相同。
   - 特別檢查：沒有任何題目因 S3、S4 變成錯誤的綠色（原本唯一的錯誤綠色 C04 反而消失）。B06 的退步原因**尚未調查**（系統把與書狀相符的內容判成當事人主張）。
2. **爭點整理**（`issues-samples --n 20 --seed 42`）：成功 **20**、失敗 **0**、`too_long` 0（之前 17／3／0）；被丟掉的爭點 1 個（1 份）；API 呼叫 5 次（快取命中 16，因為轉述句整理與部分爭點整理沿用快取）、耗時 45 秒。之前失敗的 3 份（112台上7、112台上113、114台上1071）現在都是 `ok`。爭點數分布 1 個 8 份、2 個 8 份、3 個 3 份、4 個 1 份；各欄空白比例：上訴人 14%、被上訴人 41%、原審 14%、本院 5%；第一審原告 AI 與規則一致 13、不一致 0、其餘 7。
3. **忠實率、涵蓋率：未做**（使用者決定跳過；逐格一個子代理約需 600 萬 token）。只試跑了 2 格，2 格都判「是」，樣本太小，不算忠實率。
4. **驗收**：失敗份數 0 ≤ 3 通過；忠實率與涵蓋率沒有評估，**不能宣稱 Phase M 全部通過**。沒有修改提示詞、驗證規則或門檻。

### SPEC_V5 Phase M 補記：B06 退步的原因（使用者要求調查）

- B06 的金標是 `COURT_HOLDING`，但標註備註寫明：金標段落其實是「上訴人抗辯」的轉述，第一位標註者原本標 `PARTY_ARGUMENT`，定案 `COURT_HOLDING` 是依本院「借貸須有意思表示合致」的前半句，後半句超出判決，屬題目瑕疵。
- 用已快取的回應重現（0 次 API 呼叫）：系統挑中本院段落（第 5 段）中的句子「又上訴人一再抗辯被上訴人係贈與該 300 萬元予伊……是否全然無稽？」，轉述句整理把它標為 `PARTY`，所以 L2 把證據角色算成當事人，標籤為 `PARTY_ARGUMENT`。
- 這**不是切段規則第 3 版造成的**：這份判決第 2–6 段的角色在 v2 與 v3 完全相同。差別來自轉述句整理與比對是 AI 在重建索引後重做（輸出會隨執行而變）。先前的重建前資料庫（`data/citecheck.v4.db`）裡這份判決沒有轉述句記錄，無法逐句比對。
- 該句確實是本院在轉述上訴人的抗辯，標為 `PARTY` 合理；系統的輸出與第一位標註者的看法一致。沒有修改金標、提示詞或規則。

## SPEC_V5 成果檢查後的小修正（docs/REVIEW_V5.md 問題 1、4、5、6）

- **完成了什麼**：
  - 判決頁查不到時，依原因顯示不同訊息，說法與書狀查核報告一致（`lookup.not_found_message`）。訊息顯示在首頁查詢框旁，查詢框保留輸入。
  - `db.connect()` 會把 `meta.schema_version` 更新到目前版本（只升不降）。
  - 判決頁圖例加上「其他（例如程序事項）」。
  - commit 了 `SPEC_V5.md` 與 `docs/REVIEW_V5.md`。
- **我做的解讀**：
  - 查詢是只找民事的，所以「年度已收錄卻查不到」不區分民事、刑事，一律用原本的「在最高法院民事裁判的公開資料中查不到這個字號。」，不用報告中提到「書狀沒有寫明民事或刑事」的那一句。
  - JID 不是 `TPSV` 開頭的（刑事 `TPSM` 或其他法院）視為範圍外。
- **被調整預期值的既有測試**：無。
- **pytest**：413 項通過（新增 6 項：`test_judgment_page.py` 5 項、`test_ingest.py` 1 項）。
- **沒做的事**：問題 2（忠實率與涵蓋率）、問題 3（「有利」的定義）需要 API 與新規格；問題 7 等下一版測試集。

## 判決整理實驗的成果併入正式專案（2026-11-18）

來源：`Desktop/judgment_lab` 的可行性實驗（獨立資料夾，結論見該資料夾的 `FINDINGS.md`）。使用者要求「把推薦的改進直接做進原本的專案，有問題也一併解決，讓它可以推到 GitHub 使用」。

- **完成了什麼**：
  1. **切段規則第 4 版**（`SEGMENT_RULES_VERSION = 4`，見 `docs/SEGMENT_RULES.md` 第 9 節）：
     - S5：本院標題之後以「原審／原判決／第一審」開頭的段落改標為本院（47 段，逐段看過全對）。
     - S6：當事人段落中接著寫對方抗辯或原審理由時切開（9 份判決，逐份看過全對）。
     - 裁定 0 段改變。已重建使用者的索引（重建前的資料庫備份在 `data/citecheck.v3-backup.db`）。
  2. **爭點表提示詞第 2 版**（`ISSUES_PROMPT_VERSION = 2`）：
     - 每段的句子加上編號 `{1}{2}…`，每格改為引用「段.句」，最多 3 句。程式驗證句子存在、而且出自該方，判決頁直接顯示引用的句子，並在整段原文中標出。模型若只給段落編號仍接受（相容第 1 版的格式）。
     - `favors` 重新定義為「本院在這個爭點上採取哪一方的說法」，刪掉「發回再查」的例子，欄名改為「本院採哪一方說法」（REVIEW_V5 問題 3）。第 1 版的結果仍顯示「有利」。
  3. **規則檢查**（新模組 `court_rules.py`，不用 AI）：
     - 本案結果：依主文分成廢棄發回、廢棄自為判決、一部廢棄（發回或自為判決）、上訴駁回、再審之訴駁回。433 份判決全部能分類。
     - 評價用語：本院引用句的評價用語（例如「核無違誤」「尚嫌速斷」）全部指向同一邊，而且和 AI 的「維持／不採原審」直接相反時，在該列加註提醒。
     - 漏列提醒：本院段落中有評價用語、但沒有被任何爭點引用的句子會列出（不含「上訴論旨…」「據上論結…」收尾句）。
  4. **`citecheck issues-review`**（REVIEW_V5 問題 2）：用另一個模型（`CITECHECK_REVIEW_MODEL`）逐格複核忠實率、逐件複核涵蓋率。複核模型和產生爭點表的模型相同時拒絕執行。輸出 `_review.md` 與 `_review.jsonl`。
  5. **GitHub**：
     - 新增 `.github/workflows/tests.yml`，每次推送與 pull request 都跑全部測試。
     - README 補上第一次使用要先匯入資料的步驟（資料庫不在 GitHub 上）、判決頁說明、`issues`／`issues-samples`／`issues-review` 指令、新的架構圖。
     - 測試數量徽章改為 Actions 狀態徽章。
- **我做的解讀與取捨**：
  - 實驗用的評價詞典有一個漏洞：「並無違誤」會被「違誤」誤判成不採原審。正式版改成先比對「（核／並／尚…）無違誤／違背／不合／不當」。
  - 評價用語的提醒只在「直接相反」時出現。用現有 20 份第 1 版爭點表（37 列）量測時，原本的寫法有 5 個提醒，全部是 AI 標「未論及」、但引用的本院段落同時在評價別的爭點，是誤報。改成只看直接相反後是 0 個。漏列提醒在這 20 份上也是 0 個。
  - 「原判決除假執行部分外廢棄」算整份廢棄，不算一部廢棄。
  - 精簡體例的駁回判決常在原審理由的同一句寫「經核於法並無違誤」，規則無法安全切開，只記為已知限制。
- **被調整預期值的既有測試**（都是版本號或輸入格式改變所致）：
  - `test_issues.py::test_prompt_is_verbatim`：版本 1 → 2。
  - `test_issues.py::test_input_format_numbers_speakers_and_main`：段落前加上句子編號 `{1}`。
  - `test_issues.py::test_retry_once_then_success`：儲存的提示詞版本 1 → 2。
  - `test_judgment_page.py::test_table_tags_details_and_plaintiff_label`：「有利：上訴人」→「本院採哪一方說法：上訴人」。
  - `test_judgment_page.py::test_u3_stale_result_notice`：提示中的版本 1 → 2。
- **pytest**：458 項通過（新增 45 項：`test_segment.py` 5、`test_issues.py` 10、`test_court_rules.py` 18、`test_judgment_page.py` 6、`test_issues_review.py` 6，另含參數化展開）。
- **需要使用者用 API 做的事**（我沒有金鑰，也不經手金鑰）：
  1. 重建索引會清掉已存的爭點表與轉述句整理。轉述句整理會在下次查核時自動重做；切段沒有變的判決，提示詞相同，會直接用快取，不另外付費。
  2. 爭點表要用第 2 版提示詞重做：`citecheck issues-samples --n 20`。新提示詞還沒有用真實模型跑過，要看模型是否遵守「段.句」格式（不遵守的格子會被丟掉，頁面會顯示被丟掉幾個）。
  3. 再用另一個模型執行 `citecheck issues-review --n 20`，完成 SPEC_V4 Phase IV／SPEC_V5 Phase M 的忠實率與涵蓋率。
- **沒做的事**：REVIEW_V5 問題 7（B06 題目瑕疵）依規則等下一版測試集；使用者自己的 `.gitignore` 修改與 `samples/temp.txt` 沒有動。

## SPEC_V6 Phase 0（決賽前把數字弄對；2026-12-03）

模型 gpt-6-luna（不接受 temperature，自動省略）；複核模型 gpt-6.2-sol。以下數字皆為（AI 標註，未經人工複核）。完整數字表：`eval/RESULTS.md`。

### 1. 完成了什麼
- 0.1：`evaluate.wilson_ci`、`evaluate.with_ci`；`write_results` 寫出的 `metrics.json` 每個 {num, den, rate} 都多 `ci95`（Wilson，z=1.96；分母 0 為 null）。`ratio()` 本身不變，所以既有測試不用改。新增 2 項測試。
- 0.1 基準（不需 API）：v1、v2 的 `eval --no-l2`、`eval-retrieval`、`eval-suggest` 與 Phase H 之後完全相同（v1 抽取 42/42、L1 39/42；v2 抽取 91/91、L1 84/84；檢索 17/22/23/23、30/31/31/32；相近裁判 10/10、15/15）。切段第 4 版沒有影響這些數字。
- 0.2 V1（`eval/results_v6`）：綠色精確率 14/14、問題偵測 21/21、誤報 1/15、逐題正確 31/36、不確定 0/36、法條不符 8/8、法條誤報 0/13。C5 兩個條件都通過。錯誤題目與 `results_v5` 完全相同（B01、B05、B06、C05、D01、S301），沒有標籤變化。
- 0.2 V2（`eval/results_v6_v1`）：綠色 10/10、問題偵測 15/15、誤報 0/10、逐題正確 18/25、L1 39/42。錯誤與 `results_api_v1` 完全相同。
- 0.2 V3（`prep-samples`）：40 份全部整理成功；轉述原審 64 句、轉述當事人 57 句；`data/llm_failures.log` 新增 0 筆。舊的 39 份樣本（抽樣結果不同）已刪除，與 Phase H 的做法相同。
- 0.2 V4（`eval-suggest --with-llm`，`eval/results_suggest`）：15 題，至少列出 1 筆 11 題，金標被列出 7 題；列出 15 筆，非金標 8 筆，複核「是」3 筆。**相近裁判精確率 10/15 = 0.667，低於 0.80，依規定停下回報，沒有調整 `SUGGEST_THRESHOLD`。** 5 筆「否」：A02（0.91）、A04（0.92）、A07（0.99、0.99）、A10（0.83），大多是段落只支持主張的一部分。
- 0.3 爭點表：資料庫裡已有 20 份第 2 版提示詞、切段第 4 版的爭點表（使用者 11/24 已跑過），`issues-samples` 0 次 API 呼叫，ok 20、被丟掉的爭點 2 個。`issues-review`（gpt-6.2-sol，142 次 API 呼叫，377 秒）：**忠實率 89/122 = 0.730（門檻 0.9）、涵蓋率 10/20 = 0.500（門檻 0.8），都未通過。** 沒有修改提示詞、驗證規則或門檻。
- 0.4：新增 `eval/RESULTS.md`（決賽用數字表）。

### 2. 我做的解讀
1. V4 第 3 點規格寫「用子代理複核」；這次改用 gpt-6.2-sol 透過 API 一筆一次呼叫，同樣只給主張句與段落，與 `issues-review` 用同一個複核模型。答案寫回 `suggest_extra.jsonl` 的 `ai_review`、`ai_reason`，另加 `ai_review_model`。
2. 複核模型選 gpt-6.2-sol：使用者只有 OpenAI 金鑰，從帳號可用的模型中選一個與 gpt-6-luna 不同、較新、非 pro 的版本。只在執行時傳入容器，沒有寫進使用者的環境變數。
3. V5（網頁含內容比對）11/18 已做過，這次沒有重做。

### 3. 被調整預期值的既有測試
無。

### 4. pytest
460 項通過（458 → 460，新增 2 項）。

### 5. 對決賽的影響（建議，未實作）
- 書狀查核的核心數字（綠色精確率、問題偵測）穩定，可以用；但樣本小（綠色 14 筆，區間 78.5%–100%），簡報要寫分子／分母。
- 相近裁判與爭點表目前的準確度不適合當成亮點。爭點表若要在決賽展示，需要新規格處理三件事：當事人主張要保留「主張」的語氣、保留最高法院的保留語氣、把發回的程序理由列為爭點。改提示詞後要重跑 `issues-samples` 與 `issues-review`。

### 6. 沒做或沒驗證的事
- 轉述句標得對不對沒有量測（V3 只回報數量）。
- 複核者也是 AI，沒有人工抽查複核結果。

## SPEC_V6 Phase 2（現場展示不翻車；2026-12-03）

### 1. 完成了什麼
- 2.1 降級不中斷：`llm.LLMCallError`（OpenAI 重試後仍失敗、Anthropic 的 `APIError`；Anthropic 的 401/403/404 改丟 `LLMConfigError`）。`judge.run_limited` 中單一工作丟 `LLMCallError` → 該筆結果為 None（既有流程：比對 → 不確定；轉述句整理 → 視為失敗、不給綠色）；丟 `LLMConfigError` → 停止送出，並在 client 上設 `llm_disabled`，同一次查核後面的階段也不再呼叫。錯誤以 `llm.note_error` 記在 client 上（只記例外類別與 HTTP 狀態碼，不記回應內容）。`RunStats.llm_errors`、`llm_error_message`；報告頂端顯示「內容比對時有 N 次 AI 服務呼叫沒有完成（…）…字號與條號的查核結果不受影響。」`/check` 其他任何例外 → 回表單頁與「查核時發生錯誤，請稍後再試。」，伺服器只印例外類別。
- 2.2 展示模式：`CITECHECK_OFFLINE=1` 時 `client_from_env` 回傳 `OfflineClient`（不需金鑰，仍需 `CITECHECK_MODEL`）；`CachingClient` 未命中時丟 `LLMCallError("offline cache miss")`，不算 API 呼叫。`citecheck prewarm FILE...`。`demo/README.md`。
- 2.3 表單送出後按鈕顯示經過秒數（仍是原本那一段內嵌 JavaScript）。
- 順帶（Phase 7.1 的一部分）：OpenAI／Anthropic client 記錄 token 用量，`RunStats.input_tokens`、`output_tokens`。
- 驗收：`samples/01`–`05` prewarm（第一次 8 次 API 呼叫，第二次 0 次），再以 `docker run --network none -e CITECHECK_OFFLINE=1` 查核，五份每筆結果與連網時相同。

### 2. 我做的解讀
1. `CachingClient` 的 `cache_dir` 預設值改為執行時才讀 `DEFAULT_CACHE_DIR`（測試要能改到暫存資料夾，原本的寫法在定義時就固定了）。
2. 錯誤次數記的是「呼叫次數」，不是「引用筆數」；報告文字因此寫「N 次 AI 服務呼叫」。
3. `samples/temp.txt` 是使用者自己的檔案，驗收時排除，沒有送出。
4. 三份決賽展示書狀留到 Phase 8 做；屆時用同樣方式驗收並截圖。

### 3. 被調整預期值的既有測試
無。

### 4. pytest
470 項通過（460 → 470）。新增 `tests/test_v6_phase2.py` 10 項。

## SPEC_V6 Phase 3（引號逐字比對；2026-12-03）

### 1. 先量測，再定歸屬規則（3.1.2）
- `eval/testset_v2.jsonl`、`eval/testset.jsonl` 與 `samples/` 的書狀**沒有任何引號**，無法從測試集統計。改用資料庫中 3,030 份最高法院裁判的寫法量測：
  - 引號與裁判字號距離 60 字以內：6 處。5 處在同一句、字號之後（「本院…判決…主文為「…」」「…裁定第2頁…所載：「…」」），1 處在同一句、字號之前（「即認「…」（本院72年台上字第85號原判例…）」）；距離 0–39 字。
  - 引號緊接在法條之後（「第19條第1項後段明定：「…」」「…第3條規定：「…」」）：75 處，全部在同一句。
- 據此定規則（`quote_check.attach_quotes`）：引號與引用之間不超過 40 字、中間沒有句號／分號／換行、也沒有其他引用，才歸給該引用。字號之後的引號優先；一段引號只歸給一筆引用；同一筆有多段時取最長的。**沒有採用「相鄰一句」**：量測中沒有跨句的例子，跨句反而容易歸錯。
- 引號只取最外層（「…『…』…」整段算一段）；只計文字與數字 ≥ 10 字。

### 2. 比對（3.2）
- `quote_check.check_quote`：兩邊都去掉空白（裁判原文的換行與全形空白）、全形英數轉半形、標點轉全形、『』“” 一律視為「」、臺→台。
- `EXACT`／`ELLIPSIS`（以 …、⋯、...、。。。 切開，每段依序出現）／`CLOSE`／`NOT_FOUND`／`NOT_RUN`（字號或條號查不到、沒有引號）。
- `CLOSE` 門檻 **0.85**，以 `eval/quote_threshold.py` 量測（v2 有金標段落的 32 題，各取最長一段、最多 60 字）：

| 變化 | 相似度最小值 | 中位數 | 最大值 | ≥ 0.85 |
|---|---|---|---|---|
| 原樣 | 1.000 | 1.000 | 1.000 | 32/32 |
| 改 1 字 | 0.933 | 0.978 | 0.983 | 32/32 |
| 改 2 字 | 0.867 | 0.954 | 0.967 | 32/32 |
| 改 3 字 | 0.846 | 0.933 | 0.956 | 31/32 |
| 改 20% 的字 | 0.733 | 0.806 | 0.828 | 0/32 |
| 換成另一件裁判的段落 | 0.150 | 0.238 | 0.698 | 0/32 |

  規格寫的第三種「換成同判決其他段落」會在原文中完全找到（一定是 EXACT），沒有鑑別力，改成「另一件裁判的段落」並加上「改 20%」。
- 相似度用 `difflib.SequenceMatcher.ratio`；全文滑動視窗太慢（一份裁判 2–5 萬字），改為先用 4 字（找不到再用 2 字）片段投票找出候選位置，只在前 15 個位置附近算相似度，最後把視窗對齊到真正對得上的字。
- 等級：`NOT_FOUND` 與 **`CLOSE`** 都至少「請留意」。規格只要求 NOT_FOUND；我把 CLOSE 也算進去，因為 sample 07 顯示改一個「不」字（「自不得」→「自得」）相似度仍有 0.99，意思卻相反。
- 報告：明細列出「書狀引號內的文字」；CLOSE 以刪除線（書狀有、原文沒有）與底線（原文有、書狀沒有）標出不同的字；NOT_FOUND 附「原文中最相近的一段」。法條的 CLOSE／NOT_FOUND 另加「本工具只有現行條文；如果引用的是修正前的條文，請自行確認。」用語不出現「錯誤」「捏造」。

### 3. 評測（3.3）
- `eval/make_quote_testset.py` 產生 `eval/testset_quote.jsonl`（12 題，金標由構造決定）：逐字 4 題、含刪節號 1 題、改寫 5 題（用 v2 書狀自己對見解的轉述加上引號）、改 1 字 2 題。規格要 10 題，多加 2 題 CLOSE。
- `evaluate.py` 新增 `quote_accuracy`（金標欄位 `gold_quote`）：**12/12**（`eval/results_quote`）。
- `samples/07_引號內文字不在判決中.txt`：逐字（EXACT）、刪節號（ELLIPSIS）、改一個「不」字（CLOSE 0.993）、AI 編造的引文（NOT_FOUND 0.438）、法條逐字（EXACT）。

### 4. 被調整預期值的既有測試
無。

### 5. pytest
494 項通過（470 → 494）。新增 `tests/test_v6_phase3.py` 24 項。

## SPEC_V6 Phase 4（法律正確性補強；2026-12-03）

### 1. 完成了什麼
- 4.1 修正前條文。先量測 3,030 份裁判：法規名稱前接「修正前」的寫法共 34 處，依序為「修正前」19、「N年N月N日修正前」10、「N年修正前」2、「N年N月N日修正施行前」2、「N年N月N日修正施行前之」1；「舊」「原」「修法前」0 處。法規以民法 18、土地法 9 最多。另有 1 處是「民法第205條修正施行前」（修正前寫在條號後面，指的是該條修正的時點，不是引用舊條文），不處理。
  - `extract.mark_pre_amendment`：條文引用前 20 字內以上述寫法結尾（加上「修法前」，日期可用國字）→ `pre_amendment=True`；緊接的「、第13條」「及同法第13條」（同一部法規、只寫條號）沿用。
  - 有 `pre_amendment` 的條文：條號是否存在照常查（以現行法為準）；不做內容比對（不呼叫 AI）；不做引號比對。查得到 → 綠色，說明「書狀引用的是修正前的條文。本工具只有現行條文，沒有比對內容；請到全國法規資料庫的『沿革』確認當時的條文。」查不到 → 由「請確認」降為「請留意」，附註「…修正前有、後來刪除或改了條號的條文，也會顯示為查不到…」。
- 4.2 判例與決議的固定說明：加在判例（字號被歸為「無法查核」者）與決議（其他依據）的明細。**核對紀錄**：2026-12-03 在本工具資料庫查到法院組織法第 57 條之 1 現行條文（第 2 項：未經停止適用之判例，其效力與未經選編為判例之最高法院裁判相同）；第 115 條：「中華民國一百零七年十二月七日修正之條文，自公布後六個月施行」；全國法規資料庫「沿革」第 28 筆：108 年 1 月 4 日總統令修正公布（增訂第 51-1～51-11、57-1 條）→ 施行日 108 年 7 月 4 日。`法院組織法第57條之1` 的查核結果是 FOUND（測試 `test_the_report_own_citation_is_found`）。
- 4.3 「查不到」（`NOT_FOUND_IN_SCOPE`、`NOT_FOUND_CIVIL_ONLY`）的明細加上不公開裁判的附註。

### 2. 我做的解讀
1. 規格說 4.2、4.3 的文字「上線前要請法律人確認」。團隊沒有法律背景成員，所以**程式已經加上，但確認還沒做**：12/6 工作坊請法學顧問看這兩段文字（§11 的問題清單已有），確認的人、時間、說法再補到這裡。如果顧問有意見，只要改 `report.py` 的 `ZH["NOTES"]["precedent"]` 與 `["not_public"]`。
2. 4.3 也加在 `NOT_FOUND_CIVIL_ONLY`（同樣是查不到字號）。
3. 4.1 修正前條文「查不到」降為請留意：舊條文後來刪除或改號是正常情形，紅色會誤導。

### 3. 被調整預期值的既有測試
- `tests/test_display.py::test_every_row_of_the_level_tables`：兩個「查不到」的列多了 4.3 的附註。
- `tests/test_display.py::test_extra_notes_follow_the_explanation`：同上。

### 4. pytest
507 項通過（494 → 507）。新增 `tests/test_v6_phase4.py` 13 項。

### 5. 待確認（法律人）
- [ ] 4.2 判例／決議說明文字
- [ ] 4.3 不公開裁判附註

## SPEC_V6 Phase 1（資料涵蓋；2026-12-03）

### 1. 完成了什麼
- 使用者自行登入司法院資料開放平台下載 2024-01 到 2026-09 的月份包（`20261116Update` 版），放在使用者桌面的「判決書」資料夾。缺 **202403、202404、202410**（下載清單中沒有）；瀏覽器重複下載的「(1)」副本不使用。
- 只解出「最高法院民事」（Windows `tar --options hdrcharset=CP950 … "*TPSV,*"`），放在 `data/raw/judgments_v6/`（已在 `.gitignore`）。匯入前備份 `data/citecheck.before_phase1.db`。
- 匯入 12,337 份（202602–08 以新版覆蓋）→ 資料庫共 **12,846 份**；`build-index` 新建 9,816 份。`stats`：**已涵蓋的案號年度 114、115**。
- 實測（1.1）：每月壓縮檔 180–330 MB、最高法院民事 246–538 份；解出 16 秒、匯入 120 秒、建索引 41 秒；資料庫 79 MB → 274 MB。寫進 `docs/DATA_UPDATE.md`（同時是 7.2 的更新流程文件；1.2.1 的「要下載的月份與放置路徑」也在裡面）。
- 1.2.3 迴歸（`--no-l2`）：
  - v2（`eval/results_v6_phase1_v2`）：L1 84/84（略過 7）→ **91/91（略過 0）**。
  - v1（`eval/results_v6_phase1_v1`）：仍 39/42。F01–F03 由 `DATA_NOT_COVERED` → `NOT_FOUND_CIVIL_ONLY`（規格預期 `NOT_FOUND_IN_SCOPE`）：這三題書狀沒寫「民事」，SPEC_V2 A4 之後系統會說「查不到（未寫明民事或刑事）」。第一版金標早於 A4，不改金標，照實記錄。
- 1.2.4 `samples/06_捏造的判決字號.txt`：114 年度台上字第 1376 號、115 年度台上字第 888 號、114 年度台上字第 2987 號（先查過資料庫 0 筆），三筆都是 `NOT_FOUND_IN_SCOPE`、「請確認」。

### 2. 我做的解讀
1. 方案沒有讓使用者在 A／B／C 之間選：使用者直接下載了 2024-01 以後的月份，等於方案 A 的大部分。113 年度差三個月就能完整涵蓋，報告給使用者決定要不要補。
2. 平台的「已刪除裁判」清單沒有處理，記在 `docs/DATA_UPDATE.md` §5。
3. 展示用的 AI 快取（Phase 2 的 prewarm）要在 Phase 8 用新資料重做；字號查核與內容比對的結果不受影響，但「找相近裁判」的候選會因為資料變多而不同。

### 3. 被調整預期值的既有測試
無。

### 4. pytest
507 項通過（沒有新增測試；只換資料）。

## SPEC_V6 Phase 5（評測公信力；2026-12-03）

### 1. 完成了什麼
- 5.1 `eval/build_fabricated.py`（種子 20261203）：判決 400 筆、條文 500 筆，結果見 `eval/RESULTS.md` §8。捏造字號 200/200 被標示、真實字號 0/200 誤標請確認；捏造條號 200/200、項款超出 99/100、真實條號 0/200。
  - 規格的項款測試沒限定法規；B1 只檢查民法（`STATUTE_DEEP_CHECK_LAWS`），所以這 100 筆改為只從民法抽。
  - 順帶修正：「…號民事裁判」原本沒被當成寫明民事（字號會變成「請留意」而非「請確認」）。`_KIND` 加上「裁判」（只取民事／刑事，裁判種類留空）。新增 `tests/test_v6_phase5.py` 2 項。修正後 v2 L1 仍 91/91。
- 5.2、5.3 `eval/ai_briefs/`：`run_ai_briefs.py` 產生 30 段與自我檢查、`analyze.py` 跑 CiteCheck（`--no-l2` 與含 L2 各一次）與計分；在司法院裁判書系統逐筆查詢 32 個字號（`official_lookup.json`）。結果見 `eval/RESULTS.md` §9。

### 2. 我做的解讀（與規格不同處）
1. 規格要「3 個主流聊天式 AI」。團隊只有 OpenAI API 金鑰，改用 3 個不同世代的 OpenAI API 模型，不開網路搜尋、用預設取樣。簡報要寫清楚這一點；如果要用 ChatGPT、Gemini、Claude 的網頁版重做，`analyze.py` 的流程不變，只要把輸出存成同樣格式的 `raw/*.json`。
2. 「人工逐筆到裁判書系統確認」由我用內建瀏覽器在裁判書系統的查詢表單逐筆送出（每筆間隔 0.8 秒），記錄查詢結果筆數。民國 17、29 年的「上字」判例不在裁判書系統內，列為無法確認，不算捏造。
3. 5.3 的提示多加了輸出格式（JSON 陣列），方便計分。
4. **重要發現**：AI 引用的判決全部在 114 年度以前，CiteCheck 只能回答「資料沒有涵蓋」。目前資料範圍（114、115）展示得出「抓捏造字號」（sample 06、壓力測試），但對真實的 AI 書狀幫助有限。建議使用者考慮方案 B／C（往前補到 110 或 105 年度）——每月約 250 MB 下載、匯入約 4 秒／月。

### 3. 5.4 法律人複核
未完成（團隊沒有法律背景成員；12/6 工作坊再請顧問）。簡報照規格寫：「L2 測試集為 AI 雙重標註（初次一致率 97.2%），尚未經法律專業人工複核」。

### 4. pytest
509 項通過（507 → 509）。

## SPEC_V6 Phase 6（律師與法院的工作流程；2026-12-03）

### 1. 完成了什麼
- 6.1 Word 上傳：表單改為 `multipart/form-data`，加上 `.docx` 欄位（5 MB 上限；整個表單 6 MB，超過回 413）。以標準函式庫 `email` 解析 multipart，檔案只在記憶體中處理。副檔名不是 .docx、不是 zip 格式、或 python-docx 讀不了 → 回表單「只能上傳 Word 檔（.docx）…」。有上傳檔時以檔案為準。原本的 urlencoded 送出仍然可用。
- 6.2 Word 註解版：`export_docx.py`。python-docx 1.2.0 支援 `Document.add_comment`，所以用真的 Word 註解（不需要螢光標色的備案）。上傳的 docx：在原檔上把引用所在的 run 切開再加註解，其他格式不動（測試確認粗體保留）；貼上的文字：每行一段的新文件。報告頁「下載 Word 註解版」→ `GET /export?t=…`（記憶體中保留最近 20 份、1 小時，token 為隨機值）。命令列 `check --word` 輸出 `report_comments.docx`。
  - 驗收：samples 01–07 各匯出一次，**用 Word 16 開啟**（PowerShell COM 自動化）確認註解數 3、2、2、2、1、3、7，等於各份的引用數。sample 07 以 Word 匯出含註解的 PDF：`demo/word_export_sample07.pdf`（規格要截圖；這台電腦沒有 PDF 轉圖片的工具，改存 PDF）。
- 6.3 `redact.py`：身分證字號（含新式居留證）、統一編號（前面要有「統一編號／統編」）、手機、市話（要有區碼括號或連字號）、電子郵件、地址（台灣縣市名＋路／街／大道＋號）。只改送給 AI 的主張句，送完立即還原，報告顯示原文；頁首顯示「送給 AI 服務的句子已先自動遮蔽 N 處個人資料…人名不會自動遮蔽」。量測：v2 的 91 句、v1 的 32 句、引號測試集 12 句主張句，**被替換 0 處**。
- 6.4 失敗日誌：預設只記 `{"error": 錯誤類型（冒號前、60 字內）, "raw_chars": 長度}`；`CITECHECK_DEBUG_LOG=1` 才記內容；`citecheck serve` 啟動時設 `llm.SERVE_MODE`，此設定無效。README 隱私說明已更新。

### 2. 我做的解讀
1. 錯誤訊息（例如 JSON 解析錯誤）本身可能引用模型輸出，所以預設只留冒號前的錯誤類型。
2. 統一編號只在「統一編號／統編」後面才遮蔽：8 位數字單獨出現多半是金額或案號。
3. 地址只認台灣 22 個縣市名開頭，避免把「住」「設」等字吃掉；鄉鎮村里的地址如果沒有路／街則不會被遮蔽。

### 3. 被調整預期值的既有測試
無。

### 4. pytest
539 項通過（509 → 539）。新增 `tests/test_v6_phase6.py` 30 項。

## SPEC_V6 Phase 7（未來可行性的證據；2026-12-03）

### 1. 完成了什麼
- 7.1 成本與耗時：`RunStats.cost_usd`；`CITECHECK_PRICE_IN`／`CITECHECK_PRICE_OUT`（每百萬 token 美元，使用者自填，程式不寫死價格）有設定時，報告底部顯示估計費用。`eval/cost_measure.py` 量測 samples 01–07 與 30 段 AI 書狀的首次／快取後耗時、API 呼叫與 token，結果在 `eval/RESULTS.md` §10。
- 7.2 `docs/DATA_UPDATE.md`（Phase 1 時已寫，含每月實測耗時）。
- 7.3 `citecheck export-demo-db --years 114 --years 115 --out data/demo.db`（`demo_db.py`）：全部法規＋指定年度裁判，重建全文索引與資料涵蓋資訊。實測 7,534 份裁判、162 MB、160 秒；用 `--db data/demo.db` 單獨查核 sample 06 正常（涵蓋年度 114、115）。README 加「用展示資料庫」與政府資料開放授權條款。
- 7.4 只回報（RESULTS §10.1）：本院段落全部送入的平均成本與目前前 5 段相近，最多約 2 倍；不改 `TOP_K`。
- 本地模型（qwen2.5:14b）跑 v2：綠色精確率 13/15（86.7%），未達 0.90；法條不符偵測 6/8；94 題 1,312 秒。見 RESULTS §10.2。第一次跑發現評測共用呼叫上限的錯誤（法條題全沒跑），修正後重跑。

### 2. 量測時發現並修正的問題
1. **平行呼叫的競爭狀況**：模型拒絕 `temperature` 時，兩個同時進行的呼叫都會嘗試刪除這個設定，第二個因 KeyError 中止整份查核（sample 07 實際發生）。改為每次呼叫先複製設定、只刪一次、只警告一次（`llm.py`）。新增測試。
2. **token 累計**：同一個 API 用戶端連續查核多份書狀時，報告上的 token 是累計值。網頁與命令列每次都新建用戶端，所以使用者看到的數字原本就正確；`build_report` 改為只算自己這份。`eval/results_cost/cost.json` 依序相減換算，換算方式記在檔案的 `note`。
3. `samples/temp.txt`（11/24 的未追蹤檔，不是我建立的，沒有動它）會被 `samples/*.txt` 撿到；`cost_measure.py` 改成只取編號開頭的 samples。

### 3. 被調整預期值的既有測試
無。

### 4. pytest
見 Phase 8。

## SPEC_V6 Phase 8（簡報與展示；2026-12-03）

### 1. 完成了什麼
- 8.2 展示書狀 `demo/A_AI寫的書狀.txt`、`B_原審見解.txt`、`C_正常書狀.txt`（＋`.docx`）。來源與每一處改寫寫在 `demo/README.md`：
  - A 取自 gpt-4o 的「承攬報酬給付」原文。它的捏造字號是 100 年度，改成 114 年度；2026-12-03 在裁判書系統查詢 114 年度台上字第 2870 號為 0 筆，同時確認 114 台上 552、115 台上 114、115 台上 1090 各 1 筆。
  - B 用 v2 的 A01、C04。
  - C 用真實判決中最高法院自己的論述。
- prewarm 兩次（17 → 0 次 API 呼叫）。新增 `demo/rehearse.py`：在 `--network none` 的容器內啟動網頁，A、B 貼上、C 上傳 Word（勾選內容比對），三份都是 0 次 API 呼叫、沒有快取未命中，Word 註解版 6 個註解、粗體保留。
- 8.1、8.3 `docs/pitch/決賽_簡報要點與QA.md`：簡報結構與 8 題 Q&A，數字只引用 RESULTS.md 並註明節次。`docs/pitch/` 依 `.gitignore` 不進 git，只在這台電腦上。

### 2. 做展示時發現並修正的問題
- **《民法》第490條認不出來**：gpt-4o 的 10 段中有 6 段用這種寫法（共 9 筆）。`normalize.py` 在《》〈〉緊接「第N條」時去掉括號；位置對照保留，報告與 Word 註解仍標在原文的「《民法》第490條」。《書名》第三回、《民法》之規定等不受影響。新增 `tests/test_v6_phase8.py`。

### 3. 要請使用者決定或注意的事
1. **國內 AI 捏造引用的案例**：沒有找到可查證的出處，簡報要點只放了 Mata v. Avianca（附案號），放進簡報前請自己打開出處確認。
2. **展示快取不在 git 裡**（`data/llm_cache/` 被忽略）。換電腦展示要重新 prewarm，或把 `data/llm_cache/` 一起帶走。
3. 展示時要勾選「同時比對內容是否相符」（預設不勾），已寫進 `demo/README.md`。
4. 備援影片（12/24 前）要由團隊錄製。
5. A 的 114 台上 552 被 AI 判為「相反」：書狀說「驗收後」才能請求，判決說「工作完成後」。這是模型的實際輸出，沒有調整；講解時以「引號內文字不在判決中」為重點較穩。

### 4. pytest（Phase 7＋8）
553 項通過（539 → 553）。新增 `tests/test_v6_phase7.py` 7 項、`tests/test_v6_phase8.py` 7 項；`tests/test_v6_phase6.py` 與既有測試未改。

## 補資料：202209–202306（2026-12-04）

### 1. 完成了什麼
- 使用者下載 2022-09 起的判決包。已匯入 202209–202306 共 10 個月：4,476 份，資料庫 16,813 份、356 MB。
  - 先備份為 `data/citecheck.before_2022.db`。
  - 用另一個資料夾 `data/raw/judgments_2022`，只匯入新的月份。
- **仍缺 202307–202312、202403、202404、202410**，所以完整涵蓋的年度仍是 114、115（需要時再補這 9 個月：補齊 2024 的 3 個月 → 113；再補 2023 下半年 → 112）。
- 不需要 AI 的迴歸全部相同：v2 L1 91/91、v1 39/42、捏造引用壓力測試每一組都一樣。
- AI 書狀 44 筆中，gpt-4o 引用的 111台上2470 從「資料沒有涵蓋」變成查得到。它是程序駁回的裁定，AI 引號內的文字不在其中（RESULTS §9）。

### 2. 範例引用要不要改年度
- 測試集中標為「資料沒有涵蓋」的是 80、86 年度；sample 03 刻意用 100 年度展示「資料沒有涵蓋」。補資料後都仍在範圍外，**不需要改**。
- demo A 已在 Phase 8 改成 114 年度，不需要再改。
- 新增 `demo/D_AI原文未改寫.txt`：gpt-4o 原文一字未改。比 A 更適合回答「展示書狀是不是你們做的」。

### 3. 修正
- **書狀寫「判決」但資料中是「裁定」**：報告原本照書狀的寫法顯示「判決」。
  - `JudgmentCitation.found_doc_kind` 記錄資料中的種類，明細的字號列顯示實際種類。
  - 兩者不同時加註「書狀寫的是『判決』，但這個字號在資料中是『裁定』」。只加說明，不改燈號。
  - 測試在 `tests/test_v6_phase8.py`。
- 資料增加後 demo A 的「相近裁判」候選改變，舊快取少了 2 筆回應；已重新 prewarm，並在 DATA_UPDATE、demo/README 註明資料更新後一定要重新 prewarm。

### 4. pytest
555 項通過（553 → 555）。
