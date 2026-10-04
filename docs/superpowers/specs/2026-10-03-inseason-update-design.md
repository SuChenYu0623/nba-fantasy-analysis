# 季中每日更新（子專案 B）— 設計文件

- 日期：2026-10-03
- 狀態：已實作
- 範圍：分析引擎 4 個子專案中的 B（見 `2026-10-03-preseason-valuation-design.md` §1.1）
- 依賴：子專案 A（季前預測與估值）、資料倉儲

## 1. 目標

開季後，每天把本季實際表現併入 A 的季前預測，產出每位球員的**剩餘賽季**預測與估值，並保留每日快照。C（被低估球員）與 D（每週對戰）以 B 的輸出為基礎。

### 1.1 成功標準

1. 回測（§6）中，B 在各季中時間點的平均誤差，同時優於「只用季前預測」與「只用本季數據」兩個基準；效率、上場時間、剩餘場數三項分別比較。未達成時在報告中寫明，停下由使用者決定，不直接採用。
2. 例行賽期間每次 `nba update` 後，自動寫入當日快照；例行賽以外略過並記錄原因。
3. `pytest` 全數通過。

## 2. 已確認的決策

| 決策 | 結論 |
|---|---|
| 合併方法 | 延續 A 的收縮法：季前值當作虛擬樣本，本季數據累加（§4） |
| 估值範圍 | 剩餘賽季：預測每場 × 剩餘場數；已打完的場次不計 |
| 觸發 | 接在每日 `nba update` 的 dbt 之後；另有手動指令 |
| 傷病 | 不依 ESPN 傷病狀態自動扣場；長期傷兵由使用者寫季中調整檔（§5） |
| 歷史 | 保留每日快照；同一天重跑只覆蓋當天 |
| 參數 | 全部由回測決定（§6），寫入 `projections/params.json` |

## 3. 流程與季前預測凍結

```
開季前（A）                       每日（B）
nba-analysis project ──┐          nba update：抓資料 → dbt → inseason.run(as_of=今天) → 備份
  ├ player_projection   │              讀：player_prior、本季逐場、剩餘賽程、季中調整檔、params.json
  └ player_prior（新）◄──┘              寫：inseason_projection、inseason_value（當日快照）
```

### 3.1 `as_of` 的意義

`as_of` 為美東日期（預設今天）。**已完成**＝`game_date_et < as_of` 的比賽；**剩餘**＝`game_date_et >= as_of` 的賽程。與 A 的「訓練資料嚴格早於 as_of」一致。

賽程的比賽集合與 `mart.fct_team_week_schedule` 相同（regular、cup_group、cup_knockout；排除延期／取消與佔位球隊）。

**例行賽期間**：該季開幕日 ≤ `as_of` ≤ 該季最後一場賽程日期。期間以外 B 不執行。

### 3.2 `projection.player_prior`（A 的變更）

A 的 `project` 在寫 `player_projection` 時，同時寫入季前預測的組成元件，每位球員每個鍵一列：

| 鍵 | 值（`value`） | 可信度（`strength`） |
|---|---|---|
| `r_fga`、`r_fta`、`r_tpa`、`r_pts`、`r_reb`、`r_ast`、`r_stl`、`r_blk`、`r_tov` | 收縮（與年齡調整）後的每分鐘產量 | 該球員有效樣本 n_eff ＋ 該鍵收縮強度 k（單位：分鐘） |
| `p_fg`、`p_ft`、`p_tp` | 收縮後命中率 | n_eff ＋ k（單位：出手） |
| `dd` | 雙十率 | n_eff ＋ k（單位：場） |
| `minutes` | 預測每場上場時間（含 A 的調整檔） | 不使用（NULL） |
| `avail` | 預測出賽率＝預測場數 ÷ 82 | 不使用（NULL） |

- `projection.py` 的 `project` 改為同時回傳上述元件；`player_projection` 的輸出不變。
- 訓練窗口內沒有資料的球員（只在調整檔中出現）：`value` 為收縮目標，`strength` 為 k。
- **凍結**：`as_of` ≥ 該季開幕日且 `player_prior` 已存在時，`project` 仍重算並寫入 `player_projection`，但略過 `write_prior` 並印出 `player_prior for season <s> is frozen since <opener>; kept (use --force-prior to overwrite)`（exit 0）；加 `--force-prior` 才兩者都寫。

## 4. 更新方法

以下 `S` 為 `player_prior.strength`，λ、M₀、h、G₀ 由回測決定（§6）。

### 4.1 效率與命中率、雙十率

```
更新值 = (季前值 × λ·S + 本季累計產出) / (λ·S + 本季累計曝光)
```

- 曝光：計數類用分鐘，命中率用出手，雙十用出賽場數。
- λ 是對季前資料的折扣（季前資料較舊）。λ 對所有鍵共用一個值。
- 沒有 prior 的球員（新秀、季中簽約）：季前值取 A 的收縮目標（位置平均，依 `params.json` 的 `shrink_target`），`S` 取該鍵在 A 中的收縮強度 k。所需的收縮目標與 k 由 A 的 `project` 一併算出，存在 `player_prior` 中 `player_id = '__target_<位置組>'`（G、F、C、league）的列；`avail` 鍵存 A 的全體平均出賽率 μ（§4.3）。

### 4.2 每場上場時間

```
更新上場時間 = (M₀ × 季前預測 + Σ wᵢ × 本季第 i 場分鐘) / (M₀ + Σ wᵢ)
wᵢ = 0.5 ^ (由近到遠的場次序 / h)，最近一場序號為 0
```

只計球員實際出賽（分鐘 > 0）的場次。沒有 prior 的球員：M₀ 項以 0 計（只用本季）。

### 4.3 剩餘場數

```
出賽率 = (季前出賽率 × G₀ + 本季替所屬球隊出賽場數) / (G₀ + 球隊已賽場數)
剩餘場數 = 所屬球隊剩餘賽程場數 × 出賽率
```

- **所屬球隊**：目前在任一隊名單上者，用 `mart.dim_player.current_team_id`（交易當天即切換）；否則用本季最近一場出賽的球隊；再否則 `current_team_id`；都沒有球隊者，剩餘場數為 0。回測沒有歷史名單，使用最近一場出賽的球隊。
- **球隊已賽場數**：所屬球隊在「球員本季第一次替該隊出賽日」之後（含）已完成的比賽數；本季未出賽者為 0。分子與分母都只計所屬球隊，出賽率因此落在 0–1。
- 沒有 prior 的球員：季前出賽率取 A 的全體平均出賽率 μ。

### 4.4 每場預測與估值

- 每場預測＝更新後每分鐘效率 × 更新後上場時間，結構與 A 的 `project` 輸出相同（`PROJECTION_COLUMNS`），其中 `games` 為剩餘場數。
- 估值：重用 A 的 `value_players`，`weeks` 為剩餘週數（`end_date >= as_of` 的 fantasy 週，當週算一週），方法與 τ² 沿用 A（`params.json` 的 `valuation.method`、`weekly_variance`）。
- 每場價值：同一份預測、每位球員 `games` 設為剩餘週數（每週 1 場）再估一次，存 `per_game_total`、`per_game_rank`（同 A §6.2；2026-10-03 追加，見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-teams-perspective-design.md` §3.3）。
- 球員池：`mart.dim_player.on_current_roster` 為真，或列在當日生效的季中調整檔中的球員。
- 金額：仍以 156 名額、$2400 計（「若今天重新拍賣值多少」）；2026-10-04 起替補線依 `2026-10-04-replacement-band-design.md` 的同級區間（δ 讀 `params.json` 的 `valuation.replacement_delta`，沒有時略過快照；季中不重新校準 δ）。

## 5. 季中調整檔 `projections/inseason_adjustments.csv`

| 欄位 | 必填 | 意義 |
|---|---|---|
| `season`、`player_id` | ✓ | |
| `from_date` | ✓ | 生效日（YYYY-MM-DD） |
| `return_date` | | 預計復出日；剩餘場數只計 `game_date_et >= return_date` 的賽程 |
| `minutes` | | 覆寫每場上場時間 |
| `reason`、`source` | ✓ | 依據與來源 |

- 同一球員以 `from_date <= as_of` 的最新一列為準；`return_date` 過去後該欄自動無效，`minutes` 持續有效直到被新列取代或刪除。
- 拒絕執行：缺必填欄位、同一 `(season, player_id, from_date)` 重複、日期格式錯誤、`minutes` 不在 0–48、`return_date < from_date`。
- 被覆寫的球員，快照 `adjusted` 為真。

## 6. 回測

指令 `nba-analysis backtest-inseason`。

- **季別**：2025、2026（同 A 的 `BACKTEST_TARGETS`）。每季先以 `params.json` 的 A 參數、`as_of`＝開幕日跑 `project` 取得 prior（不使用調整檔）。
- **時間點**：每個 fantasy 週的週一，從第 2 週到倒數第 4 週。
- **評估對象**：該時間點之後實際出賽 ≥ 200 分鐘的球員。
- **指標**：
  - 效率：A 的 `standardized_rmse`，以剩餘分鐘加權，11 類平均（同 A 的 `per_game_errors`，實際值取 `as_of` 之後）。
  - 上場時間：預測每場上場時間 vs `as_of` 之後實際平均，以剩餘出賽場數加權的 RMSE。
  - 剩餘場數：預測剩餘場數 vs 實際剩餘出賽場數的 RMSE。
- **候選**：λ ∈ {0.1, 0.25, 0.5, 1}；M₀ ∈ {0.5, 1, 2, 5, 10} × h ∈ {2, 3, 5, 10, 20}；G₀ ∈ {10, 20, 41}。三組互相獨立，各自以「所有時間點、兩季的平均誤差」最小者勝出（共 25 + 4 + 3 = 32 組）。
- **基準**：「只用季前」（λ→∞、M₀→∞、G₀→∞）與「只用本季」（λ=0、M₀=0、G₀=0；本季無資料者用季前）。報告逐時間點列出三者。
- **產出**：`docs/backtests/YYYY-MM-DD-inseason-backtest.md` 與 `params.json` 的 `inseason` 區塊（`lambda`、`minutes_m0`、`minutes_half_life`、`games_g0`），兩者都 commit。

## 7. 儲存

Alembic migration `0004`：

| 表 | 主鍵 | 內容 |
|---|---|---|
| `projection.player_prior` | `(season, player_id, key)` | `value`、`strength`（可 NULL）、`params_hash`、`created_at` |
| `projection.inseason_projection` | `(season, as_of, player_id)` | `player_projection` 的欄位（`games`＝剩餘場數）＋ `games_played`、`params_hash`、`created_at` |
| `projection.inseason_value` | `(season, as_of, method, player_id)` | `player_value` 的欄位（含 migration `0006` 加入的 `per_game_total`、`per_game_rank`） |

同一 `(season, as_of)` 重跑時在單一 transaction 內刪除後重寫。`params_hash` 涵蓋 `params.json` 與 `inseason_adjustments.csv`。

## 8. 指令與整合

| 指令 | 作用 |
|---|---|
| `nba-analysis inseason --season 2027 [--as-of YYYY-MM-DD]` | 產生（或補產生）該日快照 |
| `nba-analysis backtest-inseason` | §6 |
| `nba-analysis project --season 2027 [--force-prior]` | 既有指令；新增寫入 `player_prior` 與凍結檢查 |

- `nba update` 只在 dbt seed、run、test 都成功時，於 dbt 之後呼叫 `analysis.inseason.run(conn, season, as_of)`。`ingest` 因此 import `analysis`；`analysis` 仍不 import `ingest`。
- 略過（例行賽以外、該季沒有 `player_prior`、`params.json` 沒有 `inseason` 區塊）：原因寫入 `raw.ingest_run.args.inseason`（成功寫入時同欄記錄結果訊息），不算錯誤。
- 失敗：錯誤寫入 `raw.ingest_run.errors`，狀態為 `partial`，不阻擋備份。
- 季中快照之後，`nba update` 另呼叫 `analysis.moves.run`（C 的 waiver 與交易建議，12 隊各一組並覆寫 `league.roster`；2026-10-03 追加，見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-inseason-moves-web-design.md` §3.2 與 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-teams-perspective-design.md` §3.2）；季中快照略過或失敗都不影響這一步，結果記在 `args.moves`，寫入時 `counts.moves_run` ＝ 12。
- 交易建議之後，`nba update` 再呼叫 `analysis.weekly.run`（D 的每週對戰；2026-10-04 追加，見 `docs/superpowers/specs/2026-10-04-weekly-matchup-design.md` §5.2）；前面兩步略過或失敗都不影響這一步，結果記在 `args.matchup`，寫入時 `counts.matchup_run` ＝ 1。
- 同一個 commit 更新 README（指令表、分層說明）。

## 9. 架構

```
analysis/
├── inseason.py        # 新：§4 的更新計算、run()（讀 → 算 → 寫）
├── inseason_adjustments.py  # 新：§5 讀取與驗證
├── backtest_inseason.py     # 新：§6
├── projection.py      # 改：project 回傳 prior 元件
├── store.py           # 改：寫／讀 player_prior、寫快照
├── data.py            # 改：讀剩餘賽程、球隊賽程
└── cli.py             # 改：新指令、--force-prior
ingest/cli.py          # 改：update 結尾呼叫 inseason.run
migrations/versions/0004_inseason_schema.py
```

## 10. 測試

| 對象 | 方式 |
|---|---|
| 更新公式 | 本季無資料 → 等於季前值；本季資料極多 → 趨近本季值；沒有 prior 的球員用收縮目標 |
| 上場時間 | 權重依半衰期遞減；M₀=0 時等於本季加權平均 |
| 剩餘場數 | 出賽率公式、換隊後的球隊已賽場數、`return_date` 排除的賽程 |
| 調整檔 | 生效日選取、復出日過期、各種拒絕條件 |
| 剩餘週數、例行賽期間判斷 | 邊界日期（開幕日、最後一天、季後） |
| 儲存 | `nba_test`：同日重跑覆蓋、不同日並存；開季後 `project` 保留 prior 但仍更新 projection、`--force-prior` 可覆寫 prior |
| `nba update` 整合 | 略過與失敗時的 `ingest_run` 狀態 |
| 回測 | 小型人造資料跑通，基準與候選都出現在結果中 |

## 11. 不在本期範圍

- API 與網頁顯示季中估值（之後作為 leftNav 新功能）
- 子專案 C、D
- 依 ESPN 傷病狀態自動扣場
- launchd 自動排程
