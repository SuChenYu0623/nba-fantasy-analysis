# 每週對戰與先發安排（子專案 D）— 設計文件

- 日期：2026-10-04
- 狀態：已實作；2026-10-04 起 §4.3、§4.4、§4.5、§5.1（`matchup_team.win_prob_week`、`matchup_stream.delta` 改存 ΔW）、§5.2（終端機摘要）、§6.1、§6.3、§7（加本週勝率檢查）的目標函數與呈現改依 `2026-10-04-matchup-win-probability-design.md`
- 範圍：分析引擎 4 個子專案中的 D（見 `2026-10-03-preseason-valuation-design.md` §1.1），跨三個 repo：
  - `nba-fantasy-analysis`：聯盟週曆與賽程、對戰計算、校準回測、寫入資料庫、`nba update` 自動執行。
  - `nba-fantasy-api`：新增只讀 endpoint。
  - `nba-fantasy-web`：新增「對戰」頁。
- 依賴：A（季前預測、τ²）、B（季中快照、季中傷病調整檔）、C（`analysis/matchup.py`、`league/rosters.csv`、`league.roster`）

## 1. 目標

針對本週的 H2H 對戰，提供四項資訊：

1. **對戰預測**：本週對手、11 類各自的勝率、預期勝類數；週中會納入已打完的實際數據。
2. **每日先發**：剩餘每一天，10 個先發位置怎麼排、誰坐板凳。
3. **Streaming 建議**：簽哪位自由球員、丟誰，對本週預期勝類數的幫助。
4. **類別取捨**：標出本週的穩贏、必輸與關鍵類別。

12 隊都計算，網頁可切換隊伍視角。

### 1.1 成功標準

1. `nba-analysis matchup` 在終端機印出我隊本週摘要，並把 12 隊結果寫入資料庫。
2. `nba update` 在交易建議（C）之後自動執行 D。
3. 校準回測（§7）通過，D 的 k 寫入 `params.json`；未通過時停下由使用者決定。
4. 網頁「對戰」頁顯示 §6.3 的五個區塊，可切換隊伍。
5. 三個 repo 的測試全數通過。

## 2. 已確認的決策

| 決策 | 結論 |
|---|---|
| 範圍 | 對戰預測、每日先發、streaming、類別取捨四項都做 |
| 做法 | 全部以「本週預期勝類數 E」為目標（沿用 C 的常態近似） |
| 聯盟週曆 | 22 週（第 1–19 週例行賽、第 20–22 週季後賽），第 7、17 週為 14 天；人工維護 `league/weeks.csv` |
| 對戰賽程 | 人工維護 `league/schedule.csv`；季後賽對戰在確定後由使用者補列 |
| 週曆適用範圍 | 只有 D 使用聯盟週曆；A、B、C、隊伍頁維持 `mart.dim_fantasy_week` 的 25 個週一到週日（τ² 與 C 的 k=3 以 7 天週校準） |
| 聯盟規則 | 每週簽約上限 5 次；無出賽場數上限；陣容 Daily – Tomorrow（當天鎖定，變更隔天生效）；自由球員即時簽 |
| 先發位置 | PG、SG、G、SF、PF、F、C、C、Util、Util（10 格）＋ 板凳；IL 不上場；資格取自 `rosters.csv` 的 `yahoo_positions` |
| 對手陣容 | 一律依球員價值排先發（不做雙方互相最佳化） |
| 視角 | 12 隊都算，結果全部存入資料庫 |
| 校準 | 先用歷史賽季回測週初與週中勝率，選出 D 自己的單一 k（週初與週中不分開；使用者決定 2026-10-04） |

## 3. 輸入

### 3.1 `league/weeks.csv`

| 欄位 | 說明 |
|---|---|
| `season` | 季（結束年份），例如 2027 |
| `week` | 週次，1 起連號 |
| `start`、`end` | 起訖日期（含），美東日期 |
| `playoff` | `true`／`false` |

- 2026-27 季（2027）共 22 列，已由使用者提供的 Yahoo 截圖整理：

| 週 | 日期 |
|---|---|
| 1–6 | 2026-10-19 起，每週一至週日，至 11-29 |
| 7 | 2026-11-30 – 12-13（14 天） |
| 8–16 | 2026-12-14 起，每週一至週日，至 2027-02-14 |
| 17 | 2027-02-15 – 02-28（14 天，明星賽） |
| 18–19 | 2027-03-01 – 03-14 |
| 20–22（季後賽） | 2027-03-15 – 04-04 |

- 拒絕執行：缺欄位、同季週次不連號、日期區間重疊或有空隙、`start > end`、`playoff` 不是布林值。

### 3.2 `league/schedule.csv`

| 欄位 | 說明 |
|---|---|
| `season`、`week` | 對應 `weeks.csv` |
| `team_a`、`team_b` | 隊名，寫法與 `rosters.csv` 相同 |

- 2027 季已有第 1–19 週，共 114 列（使用者提供；第 12–19 週與第 1–8 週相同）。
- 拒絕執行：週次不在 `weeks.csv`、隊名不在 `rosters.csv`、同一週某隊出現超過一次、同隊自己對自己。
- 某週沒有列（季後賽對手未定）不算錯，處理見 §4.6。

### 3.3 其他輸入（沿用）

- **名單**：`league/rosters.csv`、`league/league.json`（C spec §3.1）。
- **預測**：與 C 相同（C spec §3.2）：該季有 B 快照取最新快照，否則取 A 季前預測。D 使用每場預測（不乘每週場數）。
- **賽程**：`mart.fct_team_game`（含未開打比賽），決定球員每天是否有比賽；球員所屬隊取 `mart.dim_player.current_team_id`。
- **傷病**：B 的 `projections/inseason_adjustments.csv`。有 `return_date` 的球員，該日之前的比賽不計入。
- **實際數據**：`mart.fct_player_game`。
- **自由球員**：定義同 C（預測中、`on_current_roster` 為真、不在 `rosters.csv`）。沒有 Yahoo 位置，資格由 `mart.dim_player.position` 推算：G → PG、SG、G；F → SF、PF、F；C → C；皆含 Util（使用者決定 2026-10-04）。

## 4. 計算

### 4.1 目標週與日期

- `as_of` ＝ 執行當下的美東日期（`analysis.inseason.today_et`）。
- 目標週 ＝ 包含 `as_of + 1 天` 的那一週。`as_of + 1` 早於第 1 週時取第 1 週（開季前預覽）；晚於最後一週時不執行，記為略過。（2026-11-09 起依 open_from，見 2026-11-09-yahoo-matchup-score-design.md）
- 本週的每一天分三類：

| 日期 | 數據 | 陣容 |
|---|---|---|
| `< as_of` | 實際（`fct_player_game`） | 推算（依價值） |
| `= as_of` | 預測（已有實際紀錄則用實際） | 已鎖定，推算（依價值），不給建議（2026-11-09 起依 open_from，見 2026-11-09-yahoo-matchup-score-design.md） |
| `> as_of` | 預測 | 我方依 §4.3 建議；對手依價值 |

### 4.2 每類數量與勝率

- 每場貢獻 x（球員 × 類別）：計數類為每場預測（TO 取負）；命中率類為 `投進 − 聯盟命中率 × 出手`，聯盟命中率同 C（12 隊所有非 IL 球員）。實際數據用同一公式與同一個聯盟命中率。
- 一隊本週 μ_c ＝ 已發生日的實際貢獻 ＋ 未發生日先發球員的每場預測貢獻總和。
- 不確定性只來自未發生的場次：
  - τ²_game,c ＝ τ²_week,c ÷ ḡ。τ²_week 沿用 A 的 `weekly_variance`（訓練窗口同 A）；ḡ ＝ 同一批球員週（同季出賽 ≥ 15 週）的平均每週出賽場數。
  - 一隊 n ＝ 未發生日的先發球員場次數。
  - 呼叫 `matchup.win_probs(μ_A, n_A, μ_B, n_B, k_D × τ²_game)`；k_D 讀自 `params.json` 的 `matchup.variance_scale`（§7）。
- 雙方剩餘場次都是 0 時，勝率依實際數據直接判定（多者 1、平手 0.5、少者 0；TO 少者勝）。
- E ＝ 11 類勝率總和（單一對手）。

### 4.3 每日先發

- 位置資格：`yahoo_positions` 中的位置，加上對應的組合位置（PG／SG → G；SF／PF → F；全部 → Util）。可上場的人數上限以二分圖最大匹配判定。
- 每天的候選人 ＝ 非 IL、當天有比賽、未在傷病調整檔的缺陣期間的球員。
- **依價值排**（對手、以及我方已發生與鎖定的日子）：依 A 的每場排名（`per_game_rank`，季中用最新快照的 `per_game_rank`）由高到低依序放入，放不進就坐板凳。與 `simulate.daily_lineup` 相同邏輯。
- **我方建議**（`> as_of` 的日子）：先以價值排出初始陣容；再由早到晚逐日調整一次——當天候選人超過可上場上限時，在不減少可上場人數的前提下，反覆移除「移除後 E 下降最少」的球員，直到可全部上場。
- 名單上沒有預測的球員：每場貢獻為 0，價值排在最後。
- 每天輸出每位候選人的位置（實際指派的格子名稱）或「板凳」。

### 4.4 Streaming

- 新簽球員從 `as_of + 1` 起才能上場；`as_of` 之後沒有剩餘場次（球隊沒比賽或仍在傷病缺陣期間）的自由球員不列，也不進粗篩。
- ΔE ＝ 簽 f 丟 p* 的 E − max(不動、只丟任一人) 的 E；p* 為使簽 f 後 E 最大者（失去 p 的代價算在內）；兩者都用依價值重排。只丟人就能得到的改善不算在 f 頭上。（使用者決定 2026-10-04）
- 第 1 步（粗篩）：每位自由球員 f × 我方每位非 IL 球員 p，假設 f 的剩餘場次全部先發、p 的剩餘場次全部移除，算簽 f 丟 p 的 E；每位 f 取最好的 p，取前 30 名的 f（基準對每位 f 相同，不影響排序）。
- 第 2 步（精算）：對粗篩出的 f × 每位 p，用「依價值排」重排受影響日子的陣容，重算簽 f 丟 p 的 E，取 p*；基準中「只丟 p」的 E 同樣依價值重排，每位 p 算一次。
- 依 ΔE 排序取前 10 名（ΔE ≤ 0 不列）。每筆附 f 的剩餘場數、p*、相對於達成基準的陣容改善最多與變差最多的類別（沒有則 NULL）。
- 本週已用的簽約次數無從得知，只在輸出提示「每週上限 5 次」。

### 4.5 類別取捨

| 勝率 p | 標籤 |
|---|---|
| p ≥ 0.9 | 穩贏 |
| p ≤ 0.1 | 必輸 |
| 0.3 ≤ p ≤ 0.7 | 關鍵 |
| 其他 | （無） |

只供顯示；§4.3、§4.4 以 ΔE 為準，已自然略過穩贏與必輸的類別。

### 4.6 季後賽對手未定

目標週某隊在 `schedule.csv` 沒有對戰列時：該隊只依價值排先發，不算勝率、不給 streaming；資料庫記錄對手為 NULL。

### 4.7 已知限制

- 已發生日的累積是用**目前的** `rosters.csv` 與推算陣容算的：週中換過人、或實際排法與推算不同時，會與 Yahoo 比分有落差。
- 不處理「簽了打完再丟」等連續操作；使用者每天重看建議。
- 對手陣容假設依價值排，不模擬對手的 streaming。

## 5. 分析端輸出

### 5.1 資料表（Alembic migration `0007`）

| 表 | 主鍵 | 欄位 |
|---|---|---|
| `projection.matchup_run` | `id`（bigserial） | `season`、`week`、`week_start`、`week_end`、`run_at`（timestamptz）、`as_of`（date）、`source`（同 C 的來源字串）、`my_team`、`variance_scale`、`rosters_dirty`（boolean） |
| `projection.matchup_team` | `(run_id, team)` | `opponent`（可 NULL）、`expected_wins`（可 NULL）、`games_played`、`games_remaining`（先發場次） |
| `projection.matchup_category` | `(run_id, team, category)` | `actual`、`projected`（計數類為總量，TO 存正數；命中率類為 0–1 的比例，與既有 API 一致，由網頁換算成百分比；無出手為 NULL）、`win_prob`（可 NULL） |
| `projection.matchup_lineup` | `(run_id, team, game_date, player_id)` | `slot`（`PG`…`Util` 或 `BN`）、`recommended`（boolean，`> as_of` 的我方建議為真） |
| `projection.matchup_stream` | `(run_id, team, rank)` | `add_id`、`drop_id`、`add_games`、`delta`、`gain_cat`、`loss_cat`（可 NULL） |

- `run_id` 參照 `matchup_run(id)`，`ON DELETE CASCADE`。
- 每次執行在單一 transaction 寫入 12 隊；不刪除舊資料。
- `matchup_lineup` 涵蓋本週每一天、每隊每位當天有比賽的非 IL 球員。

### 5.2 執行

- `nba-analysis matchup --season 2027`：寫資料庫，終端機印出我隊摘要（對手、E、11 類勝率與標籤、明天先發、streaming 前 5）。（2026-11-09 起依 open_from，見 2026-11-09-yahoo-matchup-score-design.md）
- `nba update`：在 C 之後呼叫同一個函式 `analysis.weekly.run(conn, season, ...)`。
  - **略過**：`weeks.csv`、`schedule.csv`、`rosters.csv`、`league.json` 或 `params.json` 的 `matchup` 區塊不存在；或已過最後一週。原因寫入 `raw.ingest_run.args.matchup`，不算錯誤。
  - **失敗**：寫入 `raw.ingest_run.errors`，狀態 `partial`，不擋備份。
  - **成功**：`args.matchup` 記錄訊息；`counts.matchup_run` ＝ 1。

## 6. API 與網頁

### 6.1 API（`nba-fantasy-api`，只讀）

`GET /api/matchup?season=&team=`：該季最新一次 `matchup_run`。`team` 省略時為 `my_team`；`season` 省略時為最新一季。

- `run`：`season`、`week`、`week_start`、`week_end`、`run_at`、`as_of`、`source`、`my_team`、`team`、`variance_scale`、`rosters_dirty`
- `opponent`、`expected_wins`、`opponent_expected_wins`（對手未定為 null）。每隊的 E 從自己的視角算（自己用建議陣容、對手依價值排），雙方相加不一定是 11；為了從目前視角一致地看，`opponent_expected_wins` ＝ 11 − `expected_wins`（使用者決定 2026-10-04）
- `categories`：11 筆 `{category, mine: {actual, projected}, opponent: {actual, projected} | null, win_prob, label}`；`label` 依 §4.5
- `lineup`：`{days: [日期…], players: [{player, yahoo_positions, slots: {日期: slot}}], recommended_from}`；`players` 依 `league.roster.roster_order`
- `streams`：`[{rank, add, drop, add_games, delta, gain_cat, loss_cat}]`
- `pairs`：本週 6 組 `{team_a, team_b, expected_wins_a, expected_wins_b}`（對手未定的隊不列）；以 `team_a` 的視角計算，`expected_wins_b` ＝ 11 − `expected_wins_a`
- 球員欄位展開為 `{player_id, name, nba_team}`，同 `/api/moves`。
- 錯誤：該季沒有 `matchup_run` → 404 `no matchup for season 2027; run nba-analysis matchup --season 2027`；`team` 不在該次執行 → 404 `team <名稱> not found`。

### 6.2 隊名與型別

網頁以 `pnpm gen:api` 重新產生型別。

### 6.3 網頁（`nba-fantasy-web`，leftNav「對戰」，`/matchup?team=`）

1. **頁首**：`TeamSelect`（沿用）；「第 N 週（起訖日期）」、對手、雙方預期勝類數（例如 `6.4 : 4.6`）、計算時間（本地時間）。`rosters_dirty` 時黃色提示「名單檔有未 commit 的修改」；季後賽對手未定時顯示「季後賽對手未定」。
2. **類別表**：11 列：類別、我方目前、我方預估、對手目前、對手預估、勝率（色塊同交易建議頁的 `rateBackground`）、標籤（穩贏／必輸／關鍵）。
3. **每日先發**：列為球員、欄為本週每一天；格子顯示位置或「板凳」，當天沒比賽留空；`recommended_from` 之前的欄位淡化。
4. **Streaming 建議**：簽、丟、剩餘場數、ΔE、改善最多、變差最多；下方「每週簽約上限 5 次」。沒有建議顯示「沒有建議」。
5. **本週對戰總覽**：6 組對戰與雙方預期勝類數。

- 點球員名字開啟估值頁的詳細面板（同交易建議頁的規則）。
- 狀態：載入中骨架；切換隊伍顯示骨架；404 顯示 `detail`；網路錯誤同其他頁。

## 7. 校準回測

指令：`nba-analysis backtest-matchup`。

- 季別：2025、2026。預測取 A 以開幕日為 `as_of` 的季前預測（同 C §6）；τ² 與 ḡ 用該季之前的訓練窗口。
- 每季以固定種子隨機組 50 個聯盟（12 隊 × 13 人，自預測金額前 200 名不重複抽取）；每週隨機配對 6 組。週次用 `mart.dim_fantasy_week`（歷史季沒有 Yahoo 週曆）。
- 雙方陣容一律依價值排（§4.3）。
- 檢查點：每週第 1 天開始前（全部用預測）與第 4 天開始前（前 3 天用實際）。對每組、每類，以 §4.2 預測勝率，與該週實際結果（依同樣陣容規則加總）比對；平手記 0.5。
- 指標、明顯偏差、k 選法、跨季檢查、通過條件與報告格式皆同 C §6（`K_GRID` 相同），並分檢查點列出 Brier 與 10 分位校準。
- 通過時把 `{"matchup": {"variance_scale": k*, "report": <報告相對路徑>}}` 合併寫入 `params.json`；未通過不動，停下由使用者決定。
- 報告：`docs/backtests/YYYY-MM-DD-matchup-calibration.md`，commit。

## 8. 架構

```
league/
├── weeks.csv            # 新：聯盟週曆（人工維護）
└── schedule.csv         # 新：對戰賽程（人工維護）
analysis/
├── calendar.py          # 新：讀取與驗證 weeks.csv、schedule.csv
├── lineup.py            # 新：位置資格、最大匹配、依價值排、依 ΔE 調整（§4.3）
├── weekly.py            # 新：§4 對戰、先發、streaming；run() 寫入 projection.matchup_*；終端機摘要
├── backtest_matchup.py  # 新：§7
└── cli.py               # 改：matchup、backtest-matchup 指令
ingest/cli.py            # 改：nba update 在 C 之後執行 D
migrations/versions/0007_matchup_schema.py
```

- `matchup.py` 不改介面；D 以 `n` ＝ 剩餘場次、`tau2` ＝ k_D × τ²_game 呼叫。
- 同一個 commit 更新 README（指令表、`league/` 檔案說明、資料表）。

## 9. 測試

| 對象 | 方式 |
|---|---|
| 週曆與賽程 | 每種拒絕條件；季後賽週沒有列不報錯 |
| 目標週 | 開季前取第 1 週；週末最後一天取下一週；14 天週；季末略過 |
| 每類數量 | 已發生日用實際、未發生日用預測；命中率類線性化與手算一致 |
| 勝率 | 剩餘場次 0 時依實際判定；剩餘場次越少越篤定 |
| 先發 | 位置資格與最大匹配；超過上限時移除 ΔE 損失最小者；IL 與傷病期間不上場；鎖定日不給建議（2026-11-09 起依 open_from，見 2026-11-09-yahoo-matchup-score-design.md） |
| Streaming | 明顯較好的自由球員排第一；新簽球員 `as_of` 當天不上場；ΔE ≤ 0 不列 |
| 季後賽對手未定 | 只排陣容、勝率與 streaming 為空 |
| 寫入 | 12 隊同一個 transaction；多次執行並存 |
| `nba update` | 成功、略過、失敗與 `ingest_run` 紀錄 |
| 校準 | 小型人造資料跑通；完美預測 → Brier 低於基準 |
| API | 測試資料庫：預設隊伍、切換隊伍、對手未定、404 |
| 網頁 | MSW：五個區塊、切換隊伍、對手未定、淡化已鎖定的日子、點名字開面板 |

三個 repo 各開一條 branch，依序實作：analysis → API → web。

## 10. 不在本期範圍

- 讀取 Yahoo 實際對戰比分與實際先發
- 追蹤本週已用的簽約次數
- 連續 streaming 規劃（簽了打完再丟）
- 對手 streaming 模擬、雙方互相最佳化陣容
- A、B、C 改用聯盟週曆
- 季後賽對手依排名自動推算
