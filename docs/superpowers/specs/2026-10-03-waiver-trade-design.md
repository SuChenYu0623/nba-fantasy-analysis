# Waiver 與交易建議（子專案 C）— 設計文件

- 日期：2026-10-03
- 狀態：已實作；2026-10-04 起 §5.2、§5.3 的交易搜尋與交易表改依 `2026-10-04-win-win-trades-design.md`
- 範圍：分析引擎 4 個子專案中的 C（見 `2026-10-03-preseason-valuation-design.md` §1.1）
- 依賴：子專案 A（季前預測、τ²）、子專案 B（季中快照，`2026-10-03-inseason-update-design.md`）

## 1. 目標

根據聯盟 12 隊的實際名單，建議對**我隊**最有利的 waiver（撿自由球員）與交易。評估標準是「我隊每週對 11 個對手的預期勝類數」的變化。

### 1.1 成功標準

1. `nba-analysis moves` 產出報告：我隊各類勝率、waiver 前 20、交易前 30。
2. 勝率模型的歷史校準（§6）不明顯偏差；報告寫入 `docs/backtests/`。若明顯偏差，停下由使用者決定。
3. `pytest` 全數通過。

## 2. 已確認的決策

| 決策 | 結論 |
|---|---|
| 情境 | waiver 與交易都做 |
| 名單來源 | 人工維護 CSV（Yahoo API 未申請）；第一版由截圖轉檔 |
| 球員價格 | 雙方都用我們的剩餘賽季估值；不使用選秀成交價 |
| 評估標準 | 對我隊的每週預期勝類數（11 類、對 11 隊平均） |
| 勝率模型 | 常態近似直接計算（§4） |
| 波動倍數 | σ² 乘以由回測選出的 k（2026-10-03 校準發現原模型過度自信） |
| 交易組合 | 1 換 1、2 換 1、1 換 2 |
| 佔優限制 | 不限制；金額差只列為參考欄位 |
| 執行方式 | 手動指令；2026-10-03 起 `nba update` 也會在季中快照後自動執行（只寫資料庫，見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-inseason-moves-web-design.md` §3.2） |
| 視角 | 2026-10-03 起每次執行 12 隊各算一次並全部存入資料庫（`moves_run.team` 為視角隊伍）；報告只寫我隊（見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-teams-perspective-design.md` §3.2） |
| 驗證 | 用歷史逐週資料做勝率校準（§6） |

## 3. 輸入

### 3.1 `league/rosters.csv`（現況，非交易流水）

2026-11-06 起由 `nba sync-rosters` 自動同步，見 `2026-11-06-yahoo-roster-sync-design.md`。

| 欄位 | 必填 | 說明 |
|---|---|---|
| `team` | ✓ | 隊名 |
| `player_id` | ✓ | ESPN 球員 ID |
| `name` | ✓ | 方便閱讀，不參與比對 |
| `yahoo_positions` | ✓ | Yahoo 位置資格，例如 `PG,SG`（C 不使用，保留給 D） |
| `slot` | ✓ | `PG`、`SG`、`G`、`SF`、`PF`、`F`、`C`、`Util`、`BN`、`IL` 之一 |

- 異動時直接修改；歷史由 git 保存。
- 拒絕執行：缺欄位或必填值、`player_id` 不在 `mart.dim_player`、同一球員出現兩次、`slot` 不在上表、隊數不是 12。
- `league/league.json`：`{"my_team": "<隊名>"}`；隊名必須存在於 `rosters.csv`。

### 3.2 球員預測

- 該季有 B 快照時，取 `as_of` 最新一天的 `projection.inseason_projection`；每週出賽場數 ＝ `games`（剩餘場數）÷ 剩餘週數（B 的 `remaining_weeks`）。
- 沒有快照時（開季前），取 A 的 `projection.player_projection`；每週出賽場數 ＝ `games` ÷ 該季週數。
- 每位球員的週期望 ＝ 每場預測 × 每週出賽場數（與 A 的 `weekly_expectation` 相同）。
- 名單上的球員若不在預測中（例如未進 B 的球員池），視為週期望 0，並在報告中列出。
- **自由球員**：預測中、`mart.dim_player.on_current_roster` 為真、且不在 `rosters.csv` 的球員。

## 4. 每週預期勝類數

陣容 R ＝ 一隊 `slot != 'IL'` 的球員。

- 每類週量 x：計數類為週期望（TO 取負）；命中率類為 `投進 − 聯盟命中率 × 出手`。聯盟命中率以 12 隊所有非 IL 球員計算。
- μ_R,c ＝ Σ_{p∈R} x_p,c；σ²_R,c ＝ k × |R| × τ²_c（τ² 沿用 A 的 `weekly_variance`，訓練窗口同 A；k 讀自 `params.json` 的 `moves.variance_scale`，由 §6 選出）。
- P(我隊在 c 類勝 T 隊) ＝ Φ((μ_我,c − μ_T,c) / √(σ²_我,c + σ²_T,c))。
- **每週預期勝類數** E ＝ (1/11) Σ_T Σ_c P(我隊在 c 類勝 T 隊)。
- 簡化：非 IL 球員全部視為上場（不處理每日 10 個先發位）；球員週起伏用聯盟平均 τ²。

## 5. 搜尋與輸出

### 5.1 Waiver

每位自由球員 f × 我隊每位非 IL 球員 d：計算「加 f、丟 d」後的 ΔE。每位 f 只留 ΔE 最大的 d，取 ΔE 前 20 名（ΔE ≤ 0 不列）。

### 5.2 交易

對每個其他隊 T，列舉：

| 組合 | 名單平衡 |
|---|---|
| 1 換 1 | 無 |
| 2 換 1（我給 2 收 1） | 我隊空出一位，用「單獨加入時 ΔE 最大」的自由球員補上 |
| 1 換 2（我給 1 收 2） | 我隊多一人，丟掉「丟了 ΔE 損失最小」的非 IL 球員 |

- 只交換雙方非 IL 球員。
- 交易後 T 隊陣容同步更新（影響我隊對 T 的勝率）。原本 T 隊不補人、不丟人；2026-10-04 起改為雙方對稱平衡：T 收到的人比給出的多時，丟掉讓 T 的 E 最大的一人；給出的比收到的多時，補上 T 的最佳自由球員（都依 T 自己的 E）。我隊 ΔE 以 T 平衡後的陣容計算，每筆另算對方 ΔE（見 `2026-10-04-win-win-trades-design.md` §3.1）。
- 各表先套用自己的條件（ΔE ≤ 0 不列），再對同一對象、同一組收到球員的多種給出／丟人排列只留 ΔE 最大的一筆（先篩選、再去重），依 ΔE 排序取前 30 名；每筆附雙方剩餘賽季金額差（收到 − 給出），各表的金額差上限見下（雙贏 ≤ +$10、接近等值 ≤ +$5）。
- 另列「接近等值的交易」：只留金額差 ≤ +$5 的交易，取 ΔE 前 30 名。
- 2026-10-04 起拿掉上述不限佔優程度的主表，改為「雙贏」表：只留我方 ΔE > 0、對方 ΔE ≥ 0 且金額差 ≤ +$10 的交易，取我方 ΔE 前 30 名（資料庫 `kind = 'win_win'`；舊的 `main` 列保留不改寫）。兩張表都附對方 ΔE（`opp_delta`）。見 `2026-10-04-win-win-trades-design.md` §3.2–§3.3。

### 5.3 報告 `reports/moves_YYYY-MM-DD.md`

1. 頁首：資料來源（B 快照日期或 A 季前預測）、名單檔的 git 狀態提示（有未 commit 的修改時註明）。
2. 我隊各類對 11 隊的平均勝率與 E。
3. Waiver 建議：撿誰、丟誰、ΔE、改善最多與變差最多的類別。
4. 雙贏交易（2026-10-04 起取代原本的「交易建議」，見 `2026-10-04-win-win-trades-design.md` §3.4）：對象隊、給出、收到、補／丟的球員、ΔE、對方 ΔE、主要改善與變差類別（沒有改善或變差的類別顯示「—」）、金額差。
5. 接近等值的交易（金額差 ≤ +$5）：欄位同上。
6. 名單上找不到預測的球員，附所屬隊名。

指令：`nba-analysis moves --season 2027`。報告只寫我隊。資料庫方面，12 隊各新增一組到 `projection.moves_*`（`team` 為視角隊伍，12 組在同一個 transaction 寫入、共用 `run_at`），並把 `rosters.csv` 現況整表覆寫到 `league.roster`（`roster_order` 為名單檔列序；2026-10-03 追加，設計見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-inseason-moves-web-design.md` §3.1 與 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-teams-perspective-design.md` §3）。

## 6. 勝率校準驗證

指令：`nba-analysis backtest-moves`。

- 季別：2025、2026（同 A 的 `BACKTEST_TARGETS`）。預測取 A 以開幕日為 `as_of` 的季前預測（不含調整檔）。
- 每季以固定種子隨機組 50 個聯盟，每個聯盟 12 隊 × 13 人，從預測金額前 200 名中抽，不重複。
- 每個聯盟、每一週、每對隊伍、每一類：以 §4 預測勝率，與該週 `mart.fct_player_week` 的實際勝負比對（實際命中率以週總投進 ÷ 總出手；平手記 0.5）。
- 只計當週雙方都有出賽紀錄的週次。
- 指標：Brier score；10 分位校準表（預測平均 vs 實際勝率）；基準為一律預測 0.5。
- **明顯偏差**：任一分位（樣本 ≥ 500）預測平均與實際勝率差超過 0.10，或 Brier 不優於基準。發生時報告寫明，停下由使用者決定。
- **波動倍數 k**：`K_GRID = (1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0)`，勝率為 Φ(z / √k)。k* ＝ 池化（兩季合併）Brier 最小者，同分取較小的 k。
- **跨季檢查**：每季以「其他季」選出的 k 評估該季，報告列出該季 Brier、基準、最大分位差距與是否通過。
- **通過條件**：池化資料在 k* 下無明顯偏差，且每季的跨季檢查都無明顯偏差。通過時才把 `{"moves": {"variance_scale": k*, "report": <報告相對路徑>}}` 合併寫入 `params.json`；未通過不動 `params.json`，停下由使用者決定。
- 報告含各 k 的池化 Brier、k*、跨季表、k* 的 10 分位校準，並附 k ＝ 1 的校準表供對照。
- 限制：k 是以季前預測校準的；B 的季中快照預測較準，合適的 k 多半較小，本期不另行建模。
- 報告：`docs/backtests/YYYY-MM-DD-moves-calibration.md`，commit。

## 7. 架構

```
league/
├── rosters.csv          # 新：聯盟名單（每日自動從 Yahoo 同步）
└── league.json          # 新：我隊隊名
analysis/
├── league.py            # 新：讀取與驗證名單，整表覆寫到 league.roster（write_roster；roster_order 為名單檔列序）
├── matchup.py           # 新：§4 每類勝率與預期勝類數
├── moves.py             # 新：§5 waiver／交易搜尋與報告；12 隊各算一次並寫入 projection.moves_*（run、write_moves）
├── backtest_moves.py    # 新：§6 校準
└── cli.py               # 改：moves、backtest-moves 指令（moves 是 moves.run 的薄包裝）
```

- `matchup.py` 只依賴預測與 τ²，不讀名單，供 D 重用。
- 同一個 commit 更新 README（指令表、名單檔說明）。

## 8. 測試

| 對象 | 方式 |
|---|---|
| 名單檔 | 每種拒絕條件；`league.json` 隊名不存在 |
| 勝率 | 兩隊相同 → 每類 0.5；差異越大越接近 1；TO 方向；命中率線性化與手算一致 |
| 預期勝類數 | 手算小例（2 隊、2 類） |
| waiver | 明顯較好的自由球員排第一；ΔE ≤ 0 不列；IL 球員不被丟 |
| 交易 | 1 換 1 手算 ΔE；2 換 1 會補自由球員；1 換 2 會丟最小損失者；T 隊陣容同步更新 |
| 預測來源 | 有 B 快照用快照、沒有用 A |
| 校準 | 小型人造資料跑通；完美預測資料 → Brier 低於基準 |

## 9. 不在本期範圍

- 每日先發位置安排、每週換人次數策略（D）
- 交易對方的補人／丟人、對方是否接受
- 網頁與 API 顯示（2026-10-03 起結果寫入資料庫，API 與網頁見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-inseason-moves-web-design.md`）
- 位置資格對估值的影響
