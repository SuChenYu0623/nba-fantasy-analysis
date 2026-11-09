# NBA Fantasy 資料倉儲

以 ESPN 為單一來源的本機 PostgreSQL 資料倉儲，支援 H2H 11 類（FG%、FT%、3PTM、3PT%、PTS、REB、AST、ST、BLK、TO、DD）的分析。
設計文件：`docs/superpowers/specs/2026-10-02-data-warehouse-design.md`

## 安裝

```bash
/opt/homebrew/bin/python3.12 -m venv venv
venv/bin/pip install -e '.[dev]'
cp .env.example .env
docker compose up -d
venv/bin/nba db up
```

PostgreSQL 對外 port 為 `55432`（只綁 127.0.0.1），連線資訊在 `.env`。

## 指令

| 指令 | 作用 |
|---|---|
| `venv/bin/nba db up` | 執行 Alembic migration（建立／升級 raw、projection、league schema） |
| `venv/bin/nba backfill --season 2026` | 回填整季（`season` 為結束年份：2025 = 2024-25）。可中斷後接續執行 |
| `venv/bin/nba backfill --season 2027` | 開季前抓下 2026-27 整季賽程 |
| `venv/bin/nba update` | 每日更新：賽程、summary、名單、傷病、新聞 → dbt → 季中快照（例行賽期間）→ waiver 與交易建議（寫入資料庫）→ 每週對戰（寫入資料庫）→ 備份 |
| `venv/bin/nba sync-rosters [--login]` | 用 Playwright 從 Yahoo Starting Rosters 頁抓 12 隊名單，依 `mart.dim_player` 對應 ESPN `player_id`，寫 `league/rosters.csv` 並自動 commit（只 `git add league/rosters.csv`，訊息 `chore: update rosters.csv (YYYY-MM-DD HH:MM)`）。結果為 `committed`／`unchanged`／`written_not_committed`（已有其他檔案在 staging 時只寫檔、不 commit）；對不到球員、隊名不在 `league/schedule.csv`、需要登入或驗證失敗、抓取逾時或瀏覽器錯誤、`.env` 缺 `YAHOO_ROSTERS_URL` 時結束碼 1，這些情況不會寫檔；`git add`／`git commit` 失敗時檔案已寫入，同樣結束碼 1。自動 commit 會落在目前 checkout 的分支，排程時間請讓 repo 停在 `main`（不要在 rebase／merge 途中）。失敗時的處理：對手改隊名 → 改 `league/schedule.csv`（若是我隊改名，也改 `league/league.json` 的 `my_team`）後重跑 `venv/bin/nba sync-rosters`；沒有 GUI session、網路中斷或 Chrome profile 被佔用 → 看 log 後手動重跑；Yahoo 跳驗證頁 → 執行 `--login`。`.env` 需要 `YAHOO_USERNAME`、`YAHOO_PASSWORD`、`YAHOO_ROSTERS_URL`；瀏覽器登入狀態存在 git 忽略的 `.yahoo-profile/`；Yahoo 會擋 headless 登入，所以抓取時會開一個可見的 Chrome 視窗（排程執行時螢幕上也會短暫出現，跑完自動關閉）；`--login` 開可見視窗手動登入，只在 Yahoo 跳驗證碼時才需要。Yahoo 與 ESPN 名字對不到的人，加進 `league/yahoo_aliases.csv`（欄位 `yahoo_player_id`、`player_id`、`note`；有列到就不做名字比對，程式不會自動寫它）。結果記在 `raw.ingest_run`（`command = sync-rosters`），`args.rosters.result` 為上述三種值之一；同一次執行在名單之後多印一行 `比分：…`：同一個瀏覽器 session 只在需要時才開 Yahoo 對戰頁，抓本週 11 類累計比分，寫入 `raw.yahoo_matchup_score`，結果記在 `raw.ingest_run`（`command = sync-matchup-score`）；比分是否涵蓋本週證據，用 ESPN 本週前一天（as_of−1）的比賽狀態在抓 Yahoo 之前查、as_of 當天的狀態在抓取之後查，每週第一天或我隊本週沒有對手時不需要（此時比分行為略過）。比分抓取失敗時該行以 `比分抓取失敗：` 開頭，只代表比分失敗，不擋名單同步、不影響 `sync-rosters` 結束碼（結束碼只看名單結果），也不擋 `nba update`；`nba update` 不會執行它，由每日排程先跑 |
| `venv/bin/nba fetch-bios` | 補抓缺出生日期的球員（ESPN core API），供年齡曲線使用 |
| `venv/bin/nba backup` | `pg_dump` 到 `backups/`，保留最近 14 份 |

每次執行都記錄在 `raw.ingest_run`；結束碼非 0 代表 `partial` 或 `failed`，錯誤明細在該表的 `errors` 欄位。`nba update` 的季中快照結果（寫入或略過的原因）記在 `args.inseason`；waiver 與交易建議的結果記在 `args.moves`，寫入時 `counts.moves_run` 為 12（每隊一組）。`league/rosters.csv`、`league/league.json`、`params.json` 的 `moves` 區塊或該季預測不存在時略過建議，不算錯誤；季中快照略過或失敗時仍會重算建議（沒有快照就用季前預測）。
本週對戰的結果記在 `args.matchup`，寫入時 `counts.matchup_run` 為 1；`league/weeks.csv`、`league/schedule.csv`、名單檔、`league.json`、`params.json` 的 `matchup` 區塊（含 `week_spread`）或該季預測不存在，或已過最後一週時略過，不算錯誤；季中快照或交易建議略過、失敗時仍會執行。

## 每日排程（crontab）

`scripts/daily_update.sh` 每天台灣時間 14:30 依序執行 `nba sync-rosters`（從 Yahoo 同步名單）與 `nba update`：先確認 `db` 容器在跑，輸出寫到 `logs/nba-update-YYYY-MM-DD.log`（保留 30 天）；`nba update` 結束碼非 0（含 Docker 沒開、`partial`）時跳 macOS 通知，script 的結束碼也只看 `nba update`；名單同步失敗（通知內容為同步輸出的第一行）或結果為 `written_not_committed`（通知「名單已寫入但未 commit」）只另外跳通知、不影響結束碼，`nba update` 照跑（沿用上一份 `rosters.csv`）；`sync-rosters` 的比分行出現 `比分抓取失敗：` 時另跳一則通知（內容為該失敗訊息），同樣不影響結束碼、不擋 `nba update`；若失敗原因是「還有比賽沒打完」（西岸晚場或延長賽），請在台北時間 16:00（陣容鎖定）前重跑 `scripts/daily_update.sh`；同步的完整輸出也寫在同一份 log。自動 commit 會落在目前 checkout 的分支，請在 14:30 前讓 repo 停在 `main`（不要在 rebase／merge 途中）。14:30 配合 Yahoo「Daily – Tomorrow」約 15:00 的截止時間，跑完後還有時間看建議、排陣容。

安裝（一次）：

1. 系統設定 → 隱私權與安全性 → 完整磁碟取用權限，加入 `/usr/sbin/cron`（repo 在 `~/Desktop`，未授權時 log 會出現 `Operation not permitted`）。
2. `crontab -e`，加入一行：

   ```
   30 14 * * * /Users/admin/Desktop/workRepo2/nba-fantasy-analysis/scripts/daily_update.sh
   ```

- 手動執行：`scripts/daily_update.sh`（效果同排程，會寫 log）。
- 查看結果：`logs/` 下當天的 log，或 `raw.ingest_run`。
- 移除：`crontab -e` 刪掉該行。
- 限制：Mac 睡眠時 cron 不會補跑，當天需手動執行；從 cron 送出的通知不保證顯示。

## 分層

| schema | 管理 | 內容 |
|---|---|---|
| `raw` | Alembic（`migrations/`） | ESPN 原始回傳（JSONB），只新增不覆蓋 |
| `staging` | dbt（`warehouse/models/staging`） | `stg_games`、`stg_player_games`、`stg_players`、`stg_player_bio`、`stg_injuries`、`stg_news`、`stg_news_athletes` |
| `mart` | dbt（`warehouse/models/mart`） | `dim_fantasy_week`、`dim_player`、`dim_team`、`fct_player_game`、`fct_player_injury`、`fct_player_week`、`fct_team_game`、`fct_team_week_schedule` |
| `projection` | Alembic + analysis | 分析結果：預測、估值、季中快照、交易建議、每週對戰 |
| `league` | Alembic + analysis | 聯盟名單，`nba-analysis moves` 與 `nba-analysis matchup` 每次覆寫 |

fantasy 週定義在 `warehouse/seeds/fantasy_weeks.csv`（美東時間週一至週日）；聯盟有合併週時直接改這個檔案。

## 備份還原

```bash
docker compose exec -T db pg_restore -U nba -d nba --clean --if-exists < backups/nba_YYYYMMDD_HHMMSS.dump
```

## 測試

```bash
venv/bin/pytest
```

測試使用同一個容器裡的 `nba_test` database，第一次執行時會自動建立。

## 分析引擎：季前初始分數與季中更新

設計文件：`docs/superpowers/specs/2026-10-03-preseason-valuation-design.md`、`docs/superpowers/specs/2026-10-03-inseason-update-design.md`

| 指令 | 作用 |
|---|---|
| `venv/bin/nba-analysis backtest` | 跑兩層回測，寫 `docs/backtests/` 報告與 `projections/params.json`（兩者都 commit） |
| `venv/bin/nba-analysis backtest-inseason` | 季中更新回測，寫 `docs/backtests/` 報告；同時優於兩個基準時才寫入 `params.json` 的 `inseason` 區塊（兩者都 commit） |
| `venv/bin/nba-analysis backtest-moves` | 勝率模型校準（隨機聯盟 × 歷史逐週資料）並選波動倍數 k，報告寫到 `docs/backtests/`；通過時把 `moves.variance_scale` 寫入 `params.json`（兩者都 commit） |
| `venv/bin/nba-analysis backtest-matchup` | 每週對戰勝率校準（隨機聯盟 × 歷史逐日資料）：以週初與第 4 天開始前兩個檢查點選 D 的波動倍數 k，再於每一天開始前（7 個檢查點）檢查本週勝率（每組配對的 W 對該週實際勝負），並選放寬係數 a（k_W ＝ k × (1 + a × f²)，f 為本週尚未發生的天數比例；取池化 Brier 最小者），報告寫到 `docs/backtests/`；類別層級與本週勝率都通過時才把 `matchup.variance_scale`、`matchup.week_spread` 寫入 `params.json`（兩者都 commit）；任一明顯偏差時結束碼 1、`params.json` 不動（沿用現有 k 與 a） |
| `venv/bin/nba-analysis review-list --season 2027` | 列出需要人工檢查上場時間的球員（換隊、新秀、出賽過少） |
| `venv/bin/nba-analysis project --season 2027` | 用 `params.json` ＋ `projections/adjustments.csv` 算預測，並寫入凍結的季前 prior（開季後只更新 `player_projection`、保留 prior；加 `--force-prior` 才覆寫 prior） |
| `venv/bin/nba-analysis calibrate-replacement --season 2027` | 校準拍賣金額的同級區間 δ（設計：`docs/superpowers/specs/2026-10-04-replacement-band-design.md`）：模擬聯盟中把一名球員換成分數差 Δ 的另一名球員，取本週勝率平均變化達 1% 的 Δ（用該季預測，有季中快照時用最新快照；用 `matchup` 區塊的 k 與 `week_spread`，週初 k_W ＝ k × (1 + a)），報告寫到 `docs/backtests/YYYY-MM-DD-replacement-band.md`，`valuation.replacement_delta` 寫入 `params.json`（其他區塊保留；兩者都 commit）；缺 `matchup` 區塊、`week_spread` 或該季預測，或平均變化始終未達 1% 時結束碼 1、什麼都不寫 |
| `venv/bin/nba-analysis value --season 2027` | 算分數、整季排名、每場排名（所有球員出賽場數視為相同，不算金額）、拍賣金額，寫入 `projection.player_value`，排名表輸出到 `reports/values_2027.md`；金額以同級區間定替補線：第 156 名總分 ± δ 以內的球員都是 $1（含第 156 名以後），總分高於「第 156 名 ＋ δ」的人依超出的分數分配其餘金額，前 156 名合計 $2400，以下 $0；δ 讀 `params.json` 的 `valuation.replacement_delta`，沒有時結束碼 1 並提示先跑 `calibrate-replacement` |
| `venv/bin/nba-analysis inseason --season 2027 [--as-of YYYY-MM-DD]` | 產生當日（或指定日）季中快照：剩餘賽季預測與估值（含每場排名；金額規則同 `value`）。`params.json` 沒有 `valuation.replacement_delta` 時略過並提示先跑 `calibrate-replacement`；季中不會自動重新校準 δ，沿用季前寫入的值（要重算可手動重跑 `calibrate-replacement`）。`nba update` 會自動執行 |
| `venv/bin/nba-analysis moves --season 2027` | 依 `league/rosters.csv` 對 12 隊各算一次 waiver 與交易建議：每隊新增一組到 `projection.moves_run`／`moves_waiver`／`moves_trade`／`moves_missing`（`team` 為該組的視角隊伍，12 組共用同一個 `run_at`，舊結果保留），並把名單現況整表覆寫到 `league.roster`；我隊的結果寫到 `reports/moves_YYYY-MM-DD.md`；交易分兩張表：雙贏交易（我方 ΔE > 0、對方 ΔE ≥ 0 且金額差 ≤ +$10）與金額差 ≤ +$5 的接近等值交易，各表先篩選、再對每個對象與收到組合只留我方 ΔE 最大的一筆，兩張表都附對方 ΔE（雙方都做名單平衡；設計：`docs/superpowers/specs/2026-10-04-win-win-trades-design.md`）；使用季中快照時，waiver 與 2 換 1 補人的自由球員（含對方補人的自由球員）、交易收到的球員只限快照日前本季有上場（上場時間 > 0）的人，季前預測或本季還沒有人上場時不過濾；我方給出、我方丟人與對方丟人不受此限；`nba update` 會自動執行（只寫資料庫，不產報告） |
| `venv/bin/nba-analysis matchup --season 2027` | 本週 H2H 對戰（設計：`docs/superpowers/specs/2026-10-04-weekly-matchup-design.md`）：依 `league/weeks.csv` 取包含 open_from 的那一週（open_from ＝ 我方建議的起始日：執行時美國太平洋時間 America/Los_Angeles 還沒過午夜鎖定就是 as_of，否則為 as_of + 1；as_of 當天已鎖定時，只有最新一次成功的 `sync-rosters` 的 roster_date ＝ as_of 才改用當天 Yahoo 的先發位置，否則依價值推算）、依 `league/schedule.csv` 取對手，12 隊各算一次 11 類勝率、本週勝率（`matchup_team.win_prob_week`，對手未定為 NULL；只有本週勝率改用放寬後的 k_W ＝ k × (1 + a × f²)，類別表的各類勝率、分組與預期勝類數仍用 k，a 為 `matchup.week_spread`、f 為本週尚未發生的天數比例，越接近週初越保守）與預期勝類數、每日先發（open_from 起為我方建議）與 streaming（兩者都以本週勝率為目標、同分時比預期勝類數；streaming 只列本週勝率增加至少 0.1%（ΔW ≥ 0.001）的前 10 名，自由球員只限 as_of 以前本季有上場的人（本季還沒有人上場時不過濾）；設計修訂：`docs/superpowers/specs/2026-10-04-matchup-win-probability-design.md`），新增一組到 `projection.matchup_run`／`matchup_team`／`matchup_category`／`matchup_lineup`／`matchup_stream`／`matchup_out`（舊結果保留；`matchup_run` 另存 `week_spread`、`method`、`projection_as_of`（預測快照日，A 季前預測為 NULL），`matchup_out` 存各球員的傷停復出日，供換人試算重建當時的輸入；migration `0010` 新增，0010 之前的執行這三欄為 NULL），並覆寫 `league.roster`；已發生的比分：兩個視角的我方這場都取自 `raw.yahoo_matchup_score`（as_of 之前的日子需要涵蓋到 as_of − 1 的比分，即 coverage_through ＝ as_of − 1；本週第一天（週起始日 ≥ as_of）不需要），`matchup_team.score_run_id` 記用了哪次抓取；沒有有效比分時，那場對戰沒有本週勝率、各類勝率、預期勝類數、先發建議與 streaming，類別的 actual／projected 為 NULL，`matchup_team.unavailable_reason` 寫原因（as_of 當天 00:00（美東）之後最新一次 `sync-matchup-score` 執行若為失敗，取其失敗訊息的第一行，否則為「找不到涵蓋到 … 的 Yahoo 比分」）；坐板凳建議只對我隊、且當天坐板凳讓本週勝率增加至少 0.01（`BENCH_MIN_GAIN`）才給，增加量存在 `matchup_lineup.bench_gain`；streaming 不變（不含坐板凳，新簽球員從 as_of + 1 起上場）；`matchup_run` 另存 `open_from`、`matchup_team` 另存 `score_run_id`、`unavailable_reason`（migration `0011`）；設計：`docs/superpowers/specs/2026-11-09-yahoo-matchup-score-design.md`；終端機印出我隊摘要（本週勝率、領先／拉鋸／落後的類別數、streaming 的本週勝率變化；沒有有效比分時只印「<我隊> 今日無建議：<原因>」）；需要 `params.json` 的 `matchup` 區塊（含 `variance_scale` 與 `week_spread`）；`nba update` 會自動執行（只寫資料庫，不印摘要） |

新版本 migration 後，執行 `nba update` / `nba-analysis value` / `nba-analysis moves` / `nba-analysis matchup` 前需先執行 `venv/bin/nba db up`；執行順序為：`nba db up` → `nba-analysis value --season <季>` (填充每場估值) → `nba-analysis moves --season <季>` (寫入 league.roster 與 12 隊資料) → `nba-analysis matchup --season <季>`（寫入本週對戰）。

聯盟名單寫在 `league/rosters.csv`（`team`、`player_id`、`name`、`yahoo_positions`、`slot`），我隊隊名寫在 `league/league.json`。名單每日排程自動從 Yahoo 同步並 commit（設計：`docs/superpowers/specs/2026-11-06-yahoo-roster-sync-design.md`），要改名單請到 Yahoo 改，未 commit 的手動修改會在下次同步時被覆蓋；`slot` 為 `IL` 的球員不計入戰力。每次執行 `moves` 都會把名單現況整表覆寫到 `league.roster`（`roster_order` 為名單檔的列序，從 1 起；API 讀這張表並依它排序）。評估標準是該隊每週對 11 隊的預期勝類數（設計：`docs/superpowers/specs/2026-10-03-waiver-trade-design.md`）。

聯盟週曆寫在 `league/weeks.csv`（`season`、`week`、`start`、`end`、`playoff`；美東日期、含起訖；週次從 1 連號，前後週不可重疊或有空隙；第 7、17 週為 14 天），對戰賽程寫在 `league/schedule.csv`（`season`、`week`、`team_a`、`team_b`，隊名寫法同 `rosters.csv`）。兩個檔案只有 `matchup` 使用，A、B、C 仍用 `fantasy_weeks.csv` 的週一到週日；季後賽對手確定後再補列，某週沒有列時該週只排先發、不算勝率與 streaming。

每季開幕前依序執行 `nba-analysis backtest` → `nba-analysis backtest-inseason` → `nba-analysis backtest-moves` → `nba-analysis backtest-matchup` → `nba-analysis project --season <季>` → `nba-analysis calibrate-replacement --season <季>` → `nba-analysis value --season <季>`；`backtest` 會重寫 `params.json`、移除 `inseason`、`moves` 與 `matchup` 三個區塊（`valuation.replacement_delta` 保留），所以之後一定要重跑 `backtest-inseason`、`backtest-moves` 與 `backtest-matchup`（`nba-analysis moves` 需要 `moves` 區塊，`nba-analysis matchup` 需要含 `week_spread` 的 `matchup` 區塊）。`calibrate-replacement` 需要 `matchup` 區塊與該季預測，所以排在 `backtest-matchup` 與 `project` 之後；`value` 與季中快照需要它寫入的 `valuation.replacement_delta`。

人工調整只能改上場時間與出賽場數，寫在 `projections/adjustments.csv`。每一列都要填 `reason` 與 `source`。

季中調整寫在 `projections/inseason_adjustments.csv`：`from_date` 起生效；傷兵填 `return_date`（復出日前的賽程不計入剩餘場數），角色改變填 `minutes`。每列都要填 `reason` 與 `source`。同一球員以生效日最新的一列為準。

季中快照（`nba-analysis inseason`）與每週對戰（`nba-analysis matchup`）也會自動套用 ESPN 傷況的復出日，不必手動填；資料來自 `stg_injuries` 的 `return_date`、`fantasy_status`，經 dbt 整理成 `mart.fct_player_injury`，取 `as_of` 當天或之前最新的一份快照。這張 mart 由 dbt 建立（沒有 migration），拉到這個版本後，先跑一次 `nba update`（或 dbt run），再手動執行 `nba-analysis inseason`／`moves`／`matchup`。手動檔與 ESPN 逐欄合併：`return_date` 手動檔有填就用手動的，否則用 ESPN 的；`minutes` 只來自手動檔。ESPN 傷兵不會擴大季中快照的球員範圍，只有名單球員與手動檔列出的球員會進快照。要把 ESPN 標為傷兵的球員改回健康，在手動檔加一列，`return_date` 填介於 `from_date` 與當天之間的日期即可，因為復出日 ≤ 當天就等於已復出。該列會一直遮蓋 ESPN 的 `return_date`，球員之後再受傷時要刪掉或修改這列。

換人試算（設計：`docs/superpowers/specs/2026-10-26-swap-simulator-design.md`）是給 API 即時呼叫的 Python 函式 `analysis.swap.swap_options(conn, drop, team=None, season=None)`，沒有 CLI 指令：指定一隊丟掉某位非 IL 球員，對每位本週 as_of 之後還有可上場場次、且本季有上場的自由球員，算出簽入後的本週勝率、預期勝類數與 11 類勝率，依本週勝率由高到低排序，同分時比預期勝類數，並回傳不換人的基準（與對戰頁同口徑）。只讀資料庫、不寫入。以該季最新一次 `matchup` 執行為基準：週次、as_of、對手、`variance_scale`、`week_spread`、預測（`projection_as_of` 那天的季中快照，NULL 時用 `method` 的 A 季前預測）與傷停復出日（`matchup_out`）都取那次存下的值；名單（`league.roster`）、逐場數據與球員所屬球隊則讀當下資料。每日排程跑完後兩者一致；若那次執行之後又手動更新過資料或名單，試算的基準可能與對戰頁的本週勝率不同（spec §3.4）。migration `0010` 之前的執行沒有這些輸入，試算會要求重跑 `nba-analysis matchup --season <季>`。migration `0011` 之前的執行 `open_from` 為 NULL，試算視為 as_of + 1（當時 as_of 一律鎖定）。2026-11-09 起試算沿用該次執行的 `open_from` 與存下的 Yahoo 比分（`matchup_team.score_run_id`）；該場對戰沒有建議（無有效比分）時拋 `SwapUnavailable`（`SwapNotFound` 的子類別，訊息為 `unavailable_reason`）；as_of 當天未鎖定時 as_of 也會以舊名單重排，新簽球員仍從 as_of + 1 起上場（見 spec 的 2026-11-09 補註）。

正式預測（`project`）只包含目前在任一球隊名單上、或列在該季調整檔裡的球員；回測則使用訓練窗口內的所有球員。

## 交叉驗證

```bash
venv/bin/python scripts/crosscheck_sdv.py --season 2026
```

下載 sportsdataverse 的 ESPN 逐場 CSV（快取在 `data/cache/`），在「球員 × 比賽」層級和倉儲比對，報告寫到 `reports/crosscheck_{season}.md`。sportsdataverse 只用來驗證，不寫進倉儲。

## ⚠️ 資料遺失警告

資料只存在 Docker volume `nba_pg_data`，不在 git 裡。

- **不要執行 `docker compose down -v`**：`-v` 會刪除 volume。
- 比賽、賽程、名單可以從 ESPN 重新回填；**傷病與新聞快照無法補回**（ESPN 只提供當下的內容）。
