# 換人試算 — 設計文件

- 日期：2026-10-26
- 狀態：草稿（待使用者核准；已經過 builder check）
- 修訂對象：
  - `2026-10-04-weekly-matchup-design.md`（D）：§5 結果表、對戰頁
  - `nba-fantasy-api/docs/superpowers/specs/2026-10-03-valuation-api-design.md`：§1「不做任何計算」
- 2026-11-09 補註：Yahoo 比分上線後（見 `2026-11-09-yahoo-matchup-score-design.md`），試算沿用該次執行的 `open_from` 與存下的 Yahoo 比分；該場對戰沒有建議時拋 `SwapUnavailable`（`SwapNotFound` 的子類別）；as_of 當天未鎖定（open_from ＝ as_of）時，as_of 當天以舊名單重排，新簽球員仍從 as_of + 1 起上場。下文「as_of 當天以前沿用舊名單」的敘述以此為準。
- 範圍：三個 repo，依序實作 analysis → API → web

## 1. 動機

對戰頁的 Streaming 表會替每位 FA 挑一個「最該丟的人」，算出換人後本週勝率的變化。但使用者的名單大多是非賣品，系統挑出來的丟人人選常常不是使用者願意丟的。

使用者想要的是：自己指定「丟 A、簽 B」，馬上看到本週各類別勝率和本週勝率怎麼變，而且是互動式的。

這個專案原本的題目是「waiver 改成短期（以贏本週為目標），跟交易建議分開」。討論後的結論是：
- 短期由對戰頁負責：既有的 Streaming 表，加上新的換人試算。
- moves 頁的整季 waiver 表保留，當作長期撿人的參考。

## 2. 已確認的決策（使用者，2026-10-26）

| 決策 | 結論 |
|---|---|
| 目標 | 撿能幫我贏下這週的球員 |
| Streaming 表 | 保留，當作「每日推薦」，維持每天先算好、存進資料庫 |
| 換人試算 | 新功能，當作「客製化計算」，由 API 即時計算 |
| 試算的畫面 | 對戰頁的獨立區塊（mockup A）：選「丟掉」和「簽入」，顯示類別勝率換前換後對照；Streaming 表每列有「試算」按鈕可以把那組帶進來 |
| 一次換多人（mockup B） | 不在這次範圍，「先 A」 |
| moves 頁的整季 waiver 表 | 保留，當作長期撿人的參考，不改 |
| 計算邏輯放哪 | 只放在 analysis，寫一份。API 用 `pip install -e ../nba-fantasy-analysis` 把 analysis 當套件 import，在請求當下呼叫。API 不自己實作計算 |
| 試算的輸入 | 全部從資料庫讀（選項 2）。資料庫目前缺的輸入，由每次 matchup 執行時一併寫入 |
| 試算結果 | 只顯示在前端，不存資料庫 |
| 試算與 Streaming 的數字不同 | 兩者口徑各自保留：試算跟「不動」比；Streaming 的 ΔW 扣掉「只丟人」就有的改善。試算區塊加一行說明 |

### 2.1 分工原則（使用者與我討論後的結論）

| repo | 負責 |
|---|---|
| analysis | 唯一的計算邏輯；批次產出每日結果（Streaming、moves、先發）；把即時計算要用的輸入寫進資料庫 |
| API | 處理請求；呼叫 analysis 的公開函式即時計算；只讀資料庫，不讀 analysis repo 的檔案 |
| web | 顯示與互動 |

判斷先算或即時算的原則：
- 每個人打開頁面都會看、問題固定的，先算好。
- 由使用者指定、組合多到算不完的，即時算。

使用者原本規劃「之後把這個功能從 analysis 剝離到 API」。這次改成「邏輯留在 analysis，執行在 API」，理由是避免同一套模型有兩份實作、彼此 drift。如果之後覺得 API 跟著裝 dbt 這類套件太重，可以再把 analysis 拆成「計算核心」和「資料管線」兩個套件，這不在這次範圍。

## 3. 我替使用者做的決定

1. **「簽入」選單依「換人後本週勝率」由高到低排序。** 同分時比預期勝類數 E。選單包含所有本週還有可上場場次的 FA。本季沒上場的 FA 照傷病自動化 spec §5.2 排除；有傷況的照樣列出，旁邊加註傷況標籤。
2. **試算的基準與頁面一致。** 「原本」用的是 `recommend()` 產生的建議陣容，跟對戰頁的本週勝率同一個口徑。「換後」同樣用 `recommend()`，對新名單重排 as_of 之後的陣容。
3. **as_of 當天以前（含當天）的陣容不改，一律沿用舊名單的陣容。**
   - 被丟掉的人：as_of 當天以前已累積的數據照算；as_of 當天如果有排先發，當天的預測也照算。
   - 簽入的人：只計 as_of 之後的場次，也就是隔天起才上場，簽約前打的比賽不算。
   - 做法：傳給 `recommend()` 的 `base` 用舊名單的陣容，`recommend()` 只重排 as_of 之後的日子。這跟 Streaming 的 `streams()` 口徑相同。
   - *（builder check 後補充）*
4. **試算以「最新一次 matchup 執行」為基準，但只固定存得下來的部分。**
   - 固定：週次、as_of、對手、參數、預測快照日、傷停復出日都取那次執行存下的值。預測讀 `projection_as_of` 那一天的 B 快照，不是「最新」快照。
   - 不固定：名單（`league.roster`）、逐場數據（`mart.fct_player_game`）、球員所屬球隊（`mart.dim_player`）都讀當下的資料。
   - 每日排程在美東凌晨跑，as_of 當天的比賽還沒打，所以平常兩者一致。只有在那次 matchup 之後又手動更新資料或名單時，試算的「原本」才會跟頁面上的數字不同。
   - 試算回傳自己的基準，網頁的「原本」欄一律顯示這個值，所以試算區塊內部永遠自洽。這種漂移不特別處理，只在 README 註明。
   - *（builder check 後修訂：原本寫「重建結果與 weekly.run 一致」，那只在資料沒更新時成立。）*
5. **可以試算任何一隊。** 對戰頁有隊伍選單，試算跟著頁面上選的隊伍走。計算成本相同，不需要特別限制。
6. **不暫存。** 每次請求都重新從資料庫讀輸入（約 0.6 秒），不在 API 記憶體裡快取。真的覺得慢再加。

## 4. 量測（2026-10-26，開發 DB，IU 信徒 week 2）

| 項目 | 時間 |
|---|---|
| 讀取輸入（`build_inputs` 之前的所有查詢） | 約 0.6 秒 |
| 12 隊完整 matchup 計算 | 約 1.1 秒 |
| 單一組「丟 p、簽 f」（依價值重排＋`_totals`＋`objective`＋`category_probs`） | 約 0.2 毫秒 |
| 12 位可丟 × 232 位 FA 全部組合 | 約 0.6 秒 |
| `recommend()` 一次 | 小於 5 毫秒 |

一次請求的預估：讀輸入 0.6 秒，加上 232 次 `recommend()` 最多約 1 秒，合計 2 秒內。

## 5. analysis

### 5.1 補進資料庫的輸入（schema 變更，migration `0010`）

試算要重建跟 matchup 執行時一樣的計算輸入（`WeekInputs`）。目前資料庫缺三樣：

| 輸入 | 現在只在 | 新增到 |
|---|---|---|
| `week_spread` | `projections/params.json` 的 matchup 區塊 | `projection.matchup_run.week_spread`（double precision） |
| 預測來源 | `load_projection` 依 `params.json` 的 `valuation.method` 決定，另取最新 B 快照 | `projection.matchup_run.method`（text）、`projection.matchup_run.projection_as_of`（date，NULL 表示用 A 季前預測） |
| 傷停復出日（手動檔與 ESPN 合併後） | `projections/inseason_adjustments.csv` 加上 `mart.fct_player_injury` | 新表 `projection.matchup_out`：`run_id`、`player_id`、`return_date`；PK 為 (`run_id`, `player_id`) |

- `projection.matchup_out` 只存 `merge_injuries(...)` 結果中 `return_date` 不為 NULL 的列，也就是 `WeekInputs.out_until` 的內容。
- 舊的 `matchup_run` 列，新欄位為 NULL。用 `week_spread IS NULL` 判斷是舊執行，不能用 `projection_as_of`，因為它為 NULL 也可能代表「用 A 季前預測」。試算遇到舊執行時回錯誤，請使用者重跑 matchup。
- `weekly.run` 在同一個 transaction 中寫入新欄位和 `matchup_out`。

### 5.2 新公開函式

新模組 `analysis/swap.py`，對外只開放：

```python
def swap_options(conn, drop: str, team: str | None = None, season: int | None = None) -> SwapResult
```

- 讀該季（省略時為最新季）最新一次 `matchup_run`，用 §5.1 存下的值和資料庫中的預測、賽程、逐場數據、`league.roster` 重建 `WeekInputs`。
- 抽出共用的組裝函式，讓 `weekly.run` 和 `swap_options` 走同一條路徑，不要寫兩份。資料沒更新時，重建結果與 `weekly.run` 當時相同（§3.4）。
- 預測：`projection_as_of` 不為 NULL 時，讀那一天的 B 快照（需要新增「讀指定日快照」的函式）；為 NULL 時，照 `load_projection` 用 `method` 讀 A 季前預測。
- 不寫入資料庫。
- `SwapResult`（dataclass）包含：
  - 這次執行的季、週、as_of、對手
  - 基準：本週勝率 W、E、11 類勝率
  - 每位 FA 一筆：`add`、`add_games`（as_of 之後可上場的場次）、W、E、11 類勝率
  - 依 W、E 由高到低排序
- 錯誤（自訂例外，API 轉成 4xx）：
  - 該季沒有 matchup 執行
  - 最新執行沒有 §5.1 的新欄位（舊執行）
  - `team` 不存在
  - `team` 本週沒有對手
  - `drop` 不是 `team` 的非 IL 球員

### 5.3 不改的部分

- Streaming 表、moves 的 waiver 與交易都不動。
- `streams()` 的演算法不動。

## 6. API

- `pyproject.toml` 新增 `nba-fantasy-analysis` 依賴。README 的安裝步驟加上 `venv/bin/pip install -e ../nba-fantasy-analysis`。
- 新端點 `GET /api/matchup/swaps?team=&drop=&season=`：
  - `team` 省略時為我的隊，與 `/api/matchup` 相同。
  - 呼叫 `analysis.swap.swap_options`，把球員 ID 展開成 `PlayerRef`（含 `injury`）。
  - 回應包含 run 資訊、`baseline`（`win_prob`、`expected_wins`、`categories[{category, win_prob}]`），以及 `options[{add, add_games, win_prob, delta, expected_wins, categories[{category, win_prob, delta}]}]`。`delta` 是相對於基準的變化。
  - §5.2 的錯誤：找不到（執行、舊執行、隊伍、對手）回 404；`drop` 不合法回 400。422 留給 FastAPI 的參數驗證。訊息寫明該怎麼處理，例如「請重跑 nba-analysis matchup --season 2027」。*（寫 plan 時修訂，原本寫 404 或 422）*
- `/api/matchup` 的 `lineup.players[]` 新增 `on_il: bool`，供網頁的「丟掉」選單排除 IL。*（寫 plan 時補充）*
- 修訂 API spec §1：把「不做任何計算或寫入」改成「不寫入；不自己實作計算邏輯，即時計算一律呼叫 analysis 的公開函式」。

## 7. 網頁

- 對戰頁在「Streaming 建議」之下新增「換人試算」區塊（mockup A）。
  - 「丟掉」選單：目前隊伍的非 IL 球員。
  - 選好丟掉的人之後呼叫 API。載入中顯示 skeleton。
  - 「簽入」選單：依 API 回傳的順序排列，每位顯示名字、傷況標籤和本週勝率變化。
  - 選定一位 FA 後，顯示 11 類「原本勝率／換後勝率／變化」對照表，最下面一列是本週勝率。改選其他 FA 時直接用已拿到的資料切換，不再呼叫 API。
  - 「清除」按鈕回到空白狀態。
  - 區塊內一行小字說明口徑，例如：「變化為跟不換人相比；Streaming 建議的 ΔW 只計簽入球員的貢獻（已扣除只丟人就有的改善），兩者數字可能不同。」
- Streaming 表每列新增「試算」按鈕：帶入該列的丟掉與簽入人選，並捲動到試算區塊。
- 切換隊伍時清空試算。
- 重新產生 OpenAPI 型別。

## 8. 不在範圍內

- 一次換多人（mockup B）
- 串接 Yahoo API 自動抓名單
- 每週簽約次數上限的檢查
- 拆分 analysis 套件
- API 端的快取

## 9. 測試重點

- analysis：
  - 測試資料庫在 `weekly.run` 之後沒有變動時，基準 W 等於該次執行寫入的 `matchup_team.win_prob_week`。
  - 被丟的人已累積的數據和 as_of 當天的預測都保留；簽入的人 as_of 當天以前（含當天）的數據不計。
  - 讀的是 `projection_as_of` 那一天的快照：之後再新增一份快照，試算結果不變。
  - `drop` 不在名單、是 IL、本週沒有對手、舊執行都回相應錯誤。
  - 選單排除本季沒上場的 FA，以及 as_of 之後沒有可上場場次的 FA。
- API：route 以替身取代 `swap_options`，測試回應的組裝與錯誤碼。計算正確性由 analysis 的測試負責。
- 網頁：
  - 選丟掉的人才呼叫 API。
  - 改選 FA 不重新呼叫。
  - 「試算」按鈕能帶入人選。
  - 切換隊伍時清空。

## 10. 留給 builder 的部分

- 共用組裝函式怎麼從 `weekly.run` 抽出、放在哪個模組。
- 從 `league.roster` 建立 `League` 的方式。
- `SwapResult` 的欄位命名。
- 網頁的選單元件和視覺細節，沿用專案現有的元件。
