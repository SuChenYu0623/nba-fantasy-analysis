# 傷病自動化 — 設計文件

- 日期：2026-10-26
- 狀態：草稿（待使用者核准）
- 修訂對象：`2026-10-03-inseason-update-design.md`（B）§5 季中調整檔、`2026-10-03-waiver-trade-design.md`（C）§3.2 自由球員、`2026-10-04-weekly-matchup-design.md`（D）streaming、`nba-fantasy-web/docs/superpowers/specs/2026-10-03-inseason-moves-web-design.md` 的推薦表
- 範圍：三個 repo，依序實作 analysis → API → web

## 1. 動機

傷停目前只能靠手動填 `projections/inseason_adjustments.csv`，但這個檔案實際上一直是空的。結果模型完全不知道誰受傷：

- 2026-10-26 的 streaming 分析把 Jalen Williams（受傷）排在第一。
- Julian Reese、Donte DiVincenzo 本季都還沒上場，也被推成首選。原因是 B 對沒上場的人沿用季前預測。

每日 update 其實已經在抓 ESPN injuries（`raw.espn_injuries` → `staging.stg_injuries`）。原始資料裡的 `details.returnDate`（預計復出日）和 `details.fantasyStatus`（OUT／GTD／OFS）實測都 100% 有值，只是 `analysis/` 完全沒用到。

目標：傷況全部自動處理，使用者只需要手動維護 `league/rosters.csv`。

## 2. 已確認的決策（使用者，2026-10-26）

| 決策 | 結論 |
|---|---|
| 傷兵在推薦清單裡 | 列出來，但標註傷況 |
| 整段期間都缺陣的 FA | 不推薦 |
| 期間內會復出的 FA | 扣掉缺陣場次後照常比較 |
| 本季沒上場過的球員 | 不推薦，適用所有 FA 推薦（moves 的 waiver、交易補位用的 FA、matchup streaming） |
| 交易對象：本季有出賽過的傷兵 | 用扣掉缺陣場次後的整季價值比較，名字旁邊標註傷況 |
| 交易對象：本季沒出賽過的球員 | 直接排除，跟 FA 一樣 |
| 傷況標註顯示在哪裡 | 只標在推薦清單：moves 的 waiver 表、交易表（收到的球員和補位 FA）、matchup 的 streaming 表。我隊名單、先發表、傷兵總表都不做 |
| 不在範圍內 | Waiver 改成短期（以贏本週為目標）、跟交易建議分開。這是下一個專案 |

## 3. 我替使用者做的決定（使用者已看過，沒有反對）

1. **保留手動檔。** `inseason_adjustments.csv` 繼續有效，仍然是填「上場時間」這類角色調整的唯一管道。同一位球員在手動檔和 ESPN 都有資料時，**逐欄合併**：
   - `return_date`：手動檔有填就用手動的，沒填就用 ESPN 的。
   - `minutes`：只來自手動檔。

   這樣只填上場時間的手動列，不會讓 ESPN 的傷停消失。想推翻 ESPN、認定某人已健康時，在手動檔把 `return_date` 填成 ≤ 當天的日期（例如等於 `from_date`），就不會扣場次。

   *（我的決定，builder check 後修訂：原本寫的是「整列以手動為準」。）*
2. **GTD 和 OUT 一樣處理**：都照 ESPN 的 returnDate 扣場次。ESPN 對 GTD 給的日期就是它自己的估計。
3. **一律用最新一份快照。** 只看最近一個 `snapshot_date`。前一天還在傷兵名單、今天不在的人，就視為已經健康。

## 4. 資料（analysis repo，dbt）

### 4.1 `stg_injuries` 加欄位

從 `injury->'details'` 取出兩個欄位：

- `return_date date`：`details->>'returnDate'` 轉成日期。原始值是 `YYYY-MM-DD` 字串。
- `fantasy_status text`：`details->'fantasyStatus'->>'abbreviation'`，值為 `OUT`、`GTD` 或 `OFS`。

注意 `status`（ESPN 的一般狀態，例如 Out、Day-To-Day）和 `fantasy_status` 可能不一致。例如 2026-10-26 的 Cooper Flagg 是 `status=Out`、`fantasy_status=GTD`。標註一律用 `fantasy_status`。

### 4.2 新 mart model：`mart.fct_player_injury`

- 內容：`stg_injuries` 的所有快照，每個 `snapshot_date` × 球員一列。
- 欄位：`snapshot_date, player_id, fantasy_status, return_date, short_comment`。
- 測試：
  - `unique(snapshot_date || '-' || player_id)`
  - `snapshot_date`、`player_id` 為 `not_null`
  - `fantasy_status` 用 `accepted_values`（OUT／GTD／OFS），設 `severity: warn`。ESPN 若新增狀態只會警告，不會讓 dbt test 失敗、擋住後面的季中快照和推薦。
- 這是新的 schema，請使用者核准時一併確認。
- **讀取規則**：
  - analysis 取 `snapshot_date ≤ as_of` 的最新一個快照。這樣補跑過去日期時，用的是當時的傷況，而不是今天的。
  - API 取最新的快照。
- **缺資料時**：
  - 當天 injuries 抓取失敗時，最新快照就是前一天的，可以接受。
  - `return_date` 為 null 時不扣場次，但仍照常標註狀態。

*（我的決定，builder check 後修訂：原本只存最新快照。）*

## 5. analysis 的行為

### 5.1 合併傷病來源

新增一個函式：從 `mart.fct_player_injury` 讀出 `snapshot_date ≤ as_of` 最新快照的傷兵，轉成跟 `active_adjustments` 相同形狀的 DataFrame。

- index 為 `player_id`。
- 欄位 `return_date` 取 ESPN 的 returnDate。
- 欄位 `minutes` 為 NaN。

再跟手動的 `active_adjustments` 合併：同一球員逐欄合併：`return_date` 手動有填用手動、否則用 ESPN，`minutes` 只來自手動檔（§3.1）；不認識的 `player_id`（不在 `dim_player`）就略過。

合併結果取代現在三個呼叫點使用的 `active_adjustments(...)`，下游邏輯不變：

- `analysis/inseason.py` `run()`：returnDate > as_of 時當作 `resume`，扣掉剩餘場次，整季價值隨之下降。moves 的 waiver 和交易都讀這份 B 快照，所以會一起生效。
- `analysis/weekly.py` `run()`：`out_until` 生效，復出日之前不排上場。streaming 原本就會排除剩餘可上場場次為 0 的 FA（`streams()` 的 `open_days`），所以「本週整週缺陣的 FA 不推薦」會自然達成。

returnDate ≤ as_of 不扣場次，這是現有行為。ESPN 對單場缺陣常給當天日期，這樣處理是對的。

季報銷（OFS）的 returnDate 會落在下個球季（例如 2027-10-01），扣完後剩餘場次為 0，價值自然趨近零，不需要特別處理。

`inseason.run` 有一個 `pool = roster ∪ adjustments.index`。這裡只聯集**手動檔**的球員；ESPN 帶進來的列不擴大 `pool`，以免把已經不在任何 NBA 名單上的傷兵寫進 B 快照。*（我的決定）*

`params_hash` 只是記錄產出依據的標籤，沒有任何地方用它決定略過重算，所以不需要把傷況納入。

### 5.2 「本季沒上場」過濾

- **定義**：「本季有上場」＝ `mart.fct_player_game` 在該季、`game_date_et < as_of` 至少有一場 `minutes > 0`。
- **套用位置**：
  1. `moves.build_state` 的 `free_agents`。這同時涵蓋 waiver 表和交易補位 FA（`_best_free_agent`）。
  2. `weekly.build_inputs` 的 `free_agents`。
  3. 交易表中「收到」的球員：在 `_trade_pool` 只從 `get` 的候選（`h`）中拿掉沒上場的對方球員。他們仍然算在對方名單裡，影響對方的 E、ΔE，也可以被選為對方的 `opp_drop`。對方名單是事實，我們只是不推薦去換他們。*（我的決定）*
- **不套用**：「給出」的我方球員，以及丟人（`drop`）的人選。那是處理我自己的名單，不屬於推薦。
- **季初例外**：該季還沒有任何一場已完賽比賽時（例如開季前用 A 季前預測），不套用這個過濾，否則所有 FA 都會被排除。

### 5.3 不改的部分

- 推薦演算法（ΔE、ΔW、排序、門檻）都不動。
- `projection.moves_*`、`projection.matchup_*` 的 schema 都不動，傷況不寫進這些表（理由見 §6）。

## 6. API（nba-fantasy-api）

傷況標註在 API 組 `PlayerRef` 時即時查詢，不由 analysis 寫入推薦結果表。理由：

- 推薦表不用改 schema。
- 網頁看到的永遠是最新傷況。

這跟我先前在對話中說的「analysis 寫入時一併存傷況」不同，是我改的決定。

- `repository.players()` LEFT JOIN `mart.fct_player_injury` 的最新快照，多回傳 `injury_status`、`injury_return_date`。
- `schemas.PlayerRef` 新增一個可為 null 的欄位：

  ```
  injury: { status: "OUT" | "GTD" | "OFS", return_date: date } | null
  ```

  沒有傷況時為 `null`。這是 API 介面變更，請使用者核准時一併確認。
- 用到 `PlayerRef` 的所有回應都會帶這個欄位，包含先發表等不顯示標註的地方。要不要顯示由網頁決定。
- 重新產生網頁用的 OpenAPI 型別。

## 7. 網頁（nba-fantasy-web）

- `features/moves/PlayerName.tsx` 加一個可選的 prop，例如 `showInjury`。開啟且 `injury` 不為 null 時，在 NBA 球隊縮寫後面顯示一個小標籤：
  - OUT 或 GTD 加上復出日：`OUT・11/9`、`GTD・11/2`
  - 季報銷只顯示：`OFS`
- 顏色：OUT、OFS 用警示色，GTD 用較淡的提醒色。細節由 builder 決定，沿用專案現有的 Tailwind token。
- 只在以下地方開啟：
  - `WaiverTable` 的加入球員
  - `TradesSection` 的收到球員和補位 FA
  - `matchup/StreamTable` 的加入球員
- 其他用到 `PlayerName` 的地方都不開啟。

## 8. 文件

同一個 commit 內一併更新：

- analysis 的 `README.md`：說明季中調整檔與 ESPN 傷況的關係、手動檔優先、`stg_injuries` 的新欄位。
- 各 repo 中所有因這次改動而描述失真的文件。
- 舊 spec 不改內文，只在本文件的「修訂對象」列出。

## 9. 測試重點

- 合併：
  - 手動檔和 ESPN 都有同一人時以手動為準。
  - ESPN 獨有的人會帶入 returnDate。
  - 不認識的 `player_id` 被略過。
- inseason：ESPN 的 returnDate > as_of 時剩餘場次減少，≤ as_of 時不變。
- weekly：本週整週缺陣的 FA 不出現在 streams；週中復出的 FA 只計算復出後的場次。
- 本季沒上場過濾：
  - FA、交易 `get`、交易補位都排除。
  - 我方給出的球員不受影響。
  - 季初沒有已完賽比賽時不過濾。
- dbt：新 model 的 unique 和 not_null 測試；`fantasy_status` 的 `accepted_values` 為 warn。
- 讀取：analysis 取 `snapshot_date ≤ as_of` 的最新快照；`return_date` 為 null 時不扣場次。
- API：`PlayerRef.injury` 有值與 null 兩種情形。
- 網頁：開啟 `showInjury` 的表格顯示標籤，未開啟的不顯示；OFS 不顯示日期。

## 10. 留給 builder 的部分

- 新函式的命名和放置位置（新模組或放在 `inseason_adjustments.py`）。
- 「本季有上場」的球員集合從哪裡讀（直接查 `fct_player_game`，或沿用各 `run()` 已經載入的 games DataFrame）。
- 標籤的視覺細節。
