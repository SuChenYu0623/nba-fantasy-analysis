# NBA Fantasy 資料倉儲 — 設計文件

- 日期：2026-10-02
- 狀態：待審閱
- 範圍：子專案 1／資料倉儲（分析引擎為後續子專案，另開 spec）

## 1. 目標與背景

### 1.1 最終用途

建立一套球員分析系統，支援以下聯盟賽制的決策：

- **賽制：** H2H Most Categories，每週一次對戰，11 類各自比較整週總數，只計整週總勝負（6:5 與 11:0 同為一勝）。
- **11 類：** FG%、FT%、3PTM、3PT%、PTS、REB、AST、ST、BLK、TO、DD。其中 TO 越低越好。
- **要支援的決策：**
  - A. 季前選秀／拍賣估價
  - B. 每週對戰（先發安排、各類勝率）
  - C. 季中 waiver／交易評估

### 1.2 本子專案的目標

提供上述分析所需的**真實數據倉儲**：

- 以 2024-25、2025-26 兩季的真實逐場數據為基底。
- 開季後（2026-27）能用一個指令持續更新。
- 分析一律從倉儲查詢真實數據，不依賴記憶，避免幻覺。

### 1.3 成功標準

1. 兩季歷史數據回填完成，`dbt test` 全數通過。
2. 回填結果與 sportsdataverse 的 `player_box_2025.csv`、`player_box_2026.csv` 交叉比對，產出差異報告；扣除已知的比賽類型差異（明星賽、NBA 盃冠軍戰）後，剩餘差異須逐筆列出並可解釋（例如 ESPN 事後修正數據）。
3. `nba update` 一個指令可完成每日更新，可重複執行且結果一致（冪等）。
4. mart 可直接查出任一球員任一 fantasy 週的 11 類原始分子／分母，以及任一球隊任一週（含未來）的出賽數。

## 2. 已確認的決策

| 決策 | 結論 |
|---|---|
| repo | 單一 repo，資料倉儲與分析引擎並存，只透過資料庫溝通 |
| 執行環境 | 先手動執行；之後再接本機 launchd 排程 |
| 資料來源 | ESPN 單一來源（`site.api.espn.com`）；歷史兩季也用同一組 API 回填 |
| 驗證來源 | sportsdataverse 的 ESPN 逐場 CSV，只用於交叉比對，不寫進倉儲 |
| 資料存放 | 本機 Docker PostgreSQL，port `55432`；資料不進 git，git 只放程式碼與 migration |
| 分層 | PG schema：`raw`、`staging`、`mart` |
| 工具 | Alembic 管 `raw`；dbt 管 `staging` 與 `mart` |
| Python | 3.12（3.10 於 2026-10 結束支援，重建 venv） |
| 比賽 summary 保存範圍 | 只保留頂層 `boxscore`、`header`、`gameInfo` 三個區塊，區塊內容不改 |
| 新聞 | 不收 summary 的 `news` 區塊（內容是抓取當下的聯盟新聞，與比賽無關）；改為每日抓 `/news` endpoint 存快照，從 2026-10-02 起累積 |
| NBA 盃 | 標註比賽類型，原始資料不刪 |
| fantasy 週 | 以美東時間（`America/New_York`）週一至週日切分，用 dbt seed 檔定義，可手動改為合併週 |

## 3. 探勘結果（2026-10-02 實測）

| 來源 | 結果 |
|---|---|
| stats.nba.com | 連線逾時（本機家用網路，帶完整瀏覽器 header 亦同） |
| cdn.nba.com | 403 |
| ESPN `site.api.espn.com` | 200，約 0.3 秒；box score 欄位涵蓋 11 類所需全部原始值 |
| sportsdataverse 發布檔 | 200 |
| Basketball-Reference | 200 |

ESPN 行為特性：

- **不支援日期範圍查詢**：`/scoreboard?dates=YYYYMMDD-YYYYMMDD` 回傳 400，賽程須逐日查詢。
- **比賽類型標註**（`events[].season.slug`、`competitions[0].type.abbreviation`、`competitions[0].notes[].headline`）：

| 比賽 | `season.slug` | `type.abbreviation` | `notes` headline |
|---|---|---|---|
| 熱身賽 | `preseason` | `STD` | 空 |
| 一般例行賽 | `regular-season` | `STD` | 空 |
| NBA 盃小組賽 | `regular-season` | `STD` | `NBA Cup - Group Play` |
| NBA 盃八強／四強 | `regular-season` | `STD` | `NBA Cup - Quarterfinals`／`Semifinals` |
| NBA 盃冠軍戰 | `regular-season` | `CC` | `NBA Cup Championship` |
| 明星賽 | `regular-season` | `ALLSTAR` | `NBA All-Star - ...` |
| 附加賽 | `play-in-season` | `STD` | `NBA Play-In - ...` |
| 季後賽 | `post-season` | `RD16` 等 | `East 1st Round - Game 1` 等 |

明星賽被 ESPN 標為 `regular-season`，是過去 ESPN 與官方出賽數不一致（例如 SGA 79 場 vs. 76 場）的可能原因。

- **summary 大小**（單場實測）：完整 411 KB／gzip 43 KB；其中 `plays` 占 64%。只取三個區塊約 5 KB（gzip）。
- **`/news`**：一次最多 50 篇，約涵蓋最近 4 天；每篇有 `id`、`published`、`headline`、`description`、`type`、`categories`。
- **`/injuries`**：回傳當下全聯盟傷病名單，每筆有 `status`、`shortComment`、`longComment`、`date`、`athlete`。
- **`/teams/{id}/roster`**：回傳球員 `id`、`displayName`、`position`、`jersey`。
- **`/teams`**：30 隊清單，用來取得 roster 的 `team_id`，只當查表用，不存 raw。
- **summary `header`** 沒有比賽類型標註（`type`、`notes`），比賽類型只能從 scoreboard 取得。
- **季別起訖**：2024-25 為 2024-10-22 至 2025-04-13；2025-26 為 2025-10-21 至 2026-04-12；2026-27 為 2026-10-20 至 2027-04-11。

## 4. 架構

### 4.1 repo 結構

```
nba-fantasy-analysis/
├── docker-compose.yml        # postgres:17，port 55432，具名 volume nba_pg_data
├── .env.example              # PG 連線資訊範本（.env 不 commit）
├── pyproject.toml            # Python 3.12；httpx、psycopg、alembic、dbt-postgres
├── alembic.ini               # script_location = %(here)s/migrations
├── migrations/               # Alembic：只管 raw schema
├── ingest/                   # Python：抓 ESPN → 寫入 raw
│   ├── config.py             #   讀 .env 的連線設定
│   ├── espn.py               #   ESPN API client（限速、重試）
│   ├── load.py               #   寫入 raw 表（雜湊去重）、raw 查詢
│   ├── pipeline.py           #   backfill／update／fetch_bios 的抓取流程
│   ├── dbt.py                #   呼叫 dbt CLI
│   ├── backup.py             #   pg_dump 與保留份數
│   └── cli.py                #   指令進入點 `nba`
├── scripts/
│   ├── record_fixtures.py    #   錄製測試用 ESPN 回傳到 tests/fixtures/
│   └── crosscheck_sdv.py     #   與 sportsdataverse CSV 交叉比對（驗收用）
├── warehouse/                # dbt 專案
│   ├── seeds/                #   fantasy_weeks.csv（_seeds.yml 定義欄位與測試）
│   ├── macros/               #   to_int、generate_schema_name
│   ├── models/staging/       #   含 ephemeral 的 stg_news_articles（新聞文章去重，不落表）
│   ├── models/mart/
│   └── tests/                #   singular dbt tests
├── backups/                  # pg_dump 輸出（gitignore）
└── tests/                    # pytest
```

### 4.2 資料流

```
ESPN API ──ingest──▶ raw (Alembic) ──dbt run──▶ staging ──dbt run──▶ mart ──▶ 分析引擎（後續子專案）
```

### 4.3 元件邊界

- **ingest** 只寫入 `raw`，不解析 box score 內容；保存抓到的資料，並記錄抓取時間與 URL。
- **dbt** 只讀 `raw`、只寫 `staging`、`mart`。所有欄位解析都在 dbt SQL 中完成。
- **分析引擎**（後續子專案）只讀 `mart`，必要時讀 `staging`；不 import `ingest`。
- 解析邏輯有誤時，修改 dbt model 後重跑即可，不需重抓 ESPN。

### 4.4 季別慣例

沿用 ESPN 慣例，`season` 以**結束年份**表示：`2025` = 2024-25 季，`2026` = 2025-26 季，`2027` = 2026-27 季。CLI 參數與所有資料表一致。

## 5. raw 層（Alembic 管理）

### 5.1 原則

- **只新增、不覆蓋**：每次抓取新增一筆，保留 ESPN 事後修正數據與賽程異動的版本歷史；staging 取每個業務 key 的最新一筆。
- **雜湊去重（僅限有業務 key 的表）**：新抓到的 `payload_sha256` 若與同一業務 key 的最新一筆相同，就不寫入。雜湊計算時排除頂層的 `timestamp` 欄位（ESPN 每次回傳都不同，roster 等 endpoint 都有）。`espn_scoreboard` 另外忽略每個 `events[].competitions[]` 內的 `tickets`（票務剩餘張數，每次抓取都在變，會讓未來日期的賽程每次都被當成新版本）；只影響雜湊，寫入的 `payload` 仍是完整內容，其他表不受影響。
- **快照表（傷病、新聞）每次執行都寫入一筆**，不去重：快照的意義就是「那一天的狀態」，即使內容相同也要留下當天的紀錄。
- **唯一的修剪**：summary 只保留三個頂層區塊；其餘表保存完整回傳。

### 5.2 共同欄位

| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | bigserial PK | |
| `fetched_at` | timestamptz | 抓取時間 |
| `source_url` | text | 實際請求的 URL |
| `payload` | jsonb | ESPN 回傳內容 |
| `payload_sha256` | text | `payload` 排除頂層 `timestamp` 後的雜湊值（`espn_scoreboard` 另排除 `events[].competitions[].tickets`） |

### 5.3 資料表

| 表 | 業務 key | endpoint | 抓取時機 |
|---|---|---|---|
| `raw.espn_scoreboard` | `game_date` (date) | `/scoreboard?dates=YYYYMMDD` | 回填：該季 10/1 至 6/30 逐日，已「結清」（當日比賽全數完賽或無比賽）的日期跳過；每日：昨天、今天、未來 14 天，加上本季過去尚未結清的日期，含從未抓過的日期（補回漏跑的日子） |
| `raw.espn_game_summary` | `event_id` (text) | `/summary?event={id}` | 比賽已完賽時抓；每日另外重抓今天與過去 3 天的已完賽比賽 |
| `raw.espn_team_roster` | `team_id` (text) | `/teams/{id}/roster` | 每日 30 隊 |
| `raw.espn_injuries` | 無（整份快照） | `/injuries` | 每日 |
| `raw.espn_news` | 無（整份快照） | `/news?limit=50` | 每日 |
| `raw.espn_athlete` | `athlete_id` (text) | core API `/athletes/{id}` | 由 `nba fetch-bios` 一次性補抓：出現在 box score、但現役名單與 `raw.espn_athlete` 皆無出生日期的球員 |

所有 endpoint 的前綴為 `https://site.api.espn.com/apis/site/v2/sports/basketball/nba`，前綴寫在 `.env`。`raw.espn_athlete` 例外，走 core API，前綴為 `https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba`（`ESPN_CORE_BASE_URL`）。

### 5.4 營運紀錄

`raw.ingest_run`：`id`、`command`（backfill／update／fetch-bios）、`args`、`started_at`、`finished_at`、`status`（running／success／partial／failed）、`counts`（jsonb，各表新增筆數）、`errors`（jsonb，失敗的請求 URL 與錯誤訊息）。

## 6. staging 層（dbt）

| 模型 | 粒度 | 主要欄位 |
|---|---|---|
| `stg_games` | 一場比賽 | `event_id`、`season`、`game_date_et`、`start_time_utc`、`home_team_id`、`away_team_id`、`home_score`、`away_score`、`status`、`is_completed`、`game_type` |
| `stg_player_games` | 一位球員 × 一場 | `event_id`、`player_id`、`display_name`（box score 上的名字）、`position`（box score 上的位置縮寫，可為 NULL）、`team_id`、`starter`、`did_not_play`、`minutes`、`fgm`、`fga`、`ftm`、`fta`、`tpm`、`tpa`、`pts`、`reb`、`ast`、`stl`、`blk`、`tov`、`oreb`、`dreb`、`pf`、`plus_minus`、`is_double_double` |
| `stg_players` | 一位球員（最新名單） | `player_id`、`display_name`、`team_id`、`position`、`jersey` |
| `stg_player_bio` | 一位球員 | `player_id`、`birth_date`；來源優先序 `espn_athlete` → 最新現役名單 `espn_team_roster`，`dateOfBirth` 取 UTC 日期 |
| `stg_injuries` | 一次快照 × 一位球員 | `snapshot_date`、`player_id`、`team_id`、`status`、`short_comment`、`long_comment`、`espn_updated_at` |
| `stg_news` | 一篇文章（依 `id` 去重） | `article_id`、`published_at`、`headline`、`description`、`article_type` |
| `stg_news_athletes` | 文章 × 球員 | `article_id`、`player_id`（由 `categories` 中的球員類別解析） |

### 6.1 規則

- **`stg_games` 以 scoreboard 為來源**：summary 的 `header` 沒有 `type` 與 `notes`，比賽類型只能從 scoreboard 判斷。同一場比賽出現在多天 scoreboard 時（延期），取 `fetched_at` 最新的一筆。
- **`game_type`** 允許值：`preseason`、`regular`、`cup_group`、`cup_knockout`（八強、四強）、`cup_final`、`allstar`、`playin`、`playoff`。依第 3 節的 ESPN 標註判定（`season.slug` 為 `preseason` → `preseason`；`play-in-season` → `playin`）。
- **`game_date_et`**：開賽時間轉成 `America/New_York` 後的日期。
- **`is_double_double`**：PTS、REB、AST、STL、BLK 中有兩項以上 ≥ 10。
- **`stg_injuries.snapshot_date`**：`fetched_at` 轉成美東時間後的日期；同一天多次抓取時取最後一筆。
- **`stg_injuries.player_id`**：ESPN 傷病資料的 `athlete` 沒有 `id` 欄位，從 `athlete.links[0].href`（`.../player/_/id/{id}/...`）解析。
- **`stg_player_games` 排除沒有 athlete id 的 box score 列**：ESPN 偶爾列出沒有 id 的球員，成績為空或 `--`，即使該球員實際有上場也一樣。已知案例：Lachlan Olbrich（Bulls），2025-26 季 2026-04-01 之前共 48 列無 id（例行賽 43、季前賽 5；其中 34 列 `didNotPlay = false`），因此倉儲缺少他至少約 15 場實際有上場的例行賽成績：
  - 8 場由交叉比對（`scripts/crosscheck_sdv.py`）抓到：sportsdataverse 有他的成績、倉儲沒有（其中 3 場得 0 分）。
  - 7 場 sportsdataverse 同樣缺他（401810150、401810372、401810547、401810560、401810577、401810633、401810760，共 28 分），只能從 PTS 加總與比分的一致性警告（第 9 節）發現。
  - 該 dbt warn 共列出 14 場 Bulls 球員 PTS 加總不等於比分（例行賽 12、季前賽 2），每場都有一列 `didNotPlay = false` 的無 id 列。
  透過 ESPN core API 補回的做法延後處理。
- 每個業務 key 取 raw 中 `fetched_at` 最新的一筆。

## 7. mart 層（dbt）

| 模型 | 粒度 | 內容 |
|---|---|---|
| `dim_fantasy_week` | 一季 × 一週 | `season`、`week_num`、`start_date`、`end_date`；來源為 seed `fantasy_weeks.csv` |
| `fct_player_game` | 計入 fantasy 的球員 × 場 | `event_id`、`player_id`、`team_id`、`position`、`season`、`week_num`、`game_date_et`、`game_type`、`minutes`、`fgm`、`fga`、`ftm`、`fta`、`tpm`、`tpa`、`pts`、`reb`、`ast`、`stl`、`blk`、`tov`、`is_double_double`；只納入 `game_type` 為 `regular`、`cup_group`、`cup_knockout` 且 `did_not_play = false` 的紀錄 |
| `fct_player_week` | 一位球員 × 一週 | `games_played`、`fgm`、`fga`、`ftm`、`fta`、`tpm`、`tpa`、`pts`、`reb`、`ast`、`stl`、`blk`、`tov`、`dd` |
| `fct_team_game` | 一支球隊 × 一場（含未來賽程） | `season`、`event_id`、`game_date_et`、`team_id`；比賽類型同 `fct_player_game`，排除延期／取消與佔位球隊；`fct_team_week_schedule` 由此彙總 |
| `fct_team_week_schedule` | 一支球隊 × 一週（含未來賽程） | `games_scheduled`；納入範圍同 `fct_player_game` 的比賽類型 |
| `dim_player` | 一位球員 | `player_id`、`display_name`、`current_team_id`、`position`、`jersey`、`last_game_date`、`on_current_roster`；範圍為 `stg_player_games` 與 `stg_players` 出現過的所有球員 |
| `dim_team` | 一支球隊（最新 roster） | `team_id`、`abbreviation`、`display_name`；供 `nba-fantasy-api` 顯示球隊縮寫 |

### 7.1 規則

- **命中率只存分子與分母**（FGM/FGA、FTM/FTA、3PM/3PA），不存百分比。H2H 的命中率是整週總投進數除以總出手數，平均每場命中率會算錯。
- **fantasy 週**：seed 預設以美東時間週一至週日切分，涵蓋 2023–2027 五季；聯盟若有合併週，直接修改 seed。比賽依 `game_date_et` 歸屬週次。
- **`fct_team_game` 排除佔位球隊**（`fct_team_week_schedule` 由它彙總，因此同樣排除）：NBA Cup 淘汰賽對手尚未決定時，ESPN 以佔位 team id（`-1`、`-2`…，實測見於 2027 季第 7–8 週）列出比賽；`team_id` 以 `-` 開頭者不計入（`stg_games` 照原樣保留），真正的對手球隊仍計入該場。
- **`dim_player` 的名字來源**：`stg_players` 只含目前名單上的球員，退役、未簽約、海外球員沒有名字。`display_name` 優先用目前名單，否則取該球員最近一場（`start_time_utc`）box score 上的名字；`current_team_id`、`position`、`jersey` 只來自目前名單（不在名單上為 NULL）；`last_game_date` 為所有 `stg_player_games` 列（含 `did_not_play`）的最大 `game_date_et`，只在名單上的球員為 NULL；不需新增 API 呼叫。
- `cup_final`、`allstar`、`playin`、`playoff` 不計入 mart，但完整保留在 staging，分析端如需納入可自行查詢。

## 8. ingest 行為

### 8.1 CLI

| 指令 | 作用 |
|---|---|
| `nba db up` | `alembic upgrade head` |
| `nba backfill --season 2025` | 逐日抓該季賽程 → 抓所有已完賽比賽的 summary → `dbt run` → `dbt test`。可接續執行：raw 已有、且最新一筆狀態為已完賽的比賽會跳過 |
| `nba backfill --season 2027` | 同上；用於開季前一次抓下 2026-27 整季賽程，讓 `fct_team_week_schedule` 涵蓋全季未來賽程（未開打的比賽沒有 summary 可抓） |
| `nba update` | 賽程（昨天、今天、未來 14 天，加上本季過去尚未結清或從未抓過的日期）→ 已完賽比賽 summary（含今天與過去 3 天重抓）→ 30 隊名單 → 傷病 → 新聞 → `dbt run` → `dbt test` → `pg_dump` |
| `nba fetch-bios` | 補抓出現在 box score 但沒有出生日期的球員（core API `/athletes/{id}`）→ `raw.espn_athlete` → `dbt run` → `dbt test`。已抓過的球員不重抓 |
| `nba backup` | `pg_dump` 到 `backups/`，保留最近 14 份 |

### 8.2 請求行為

- 限速：每秒最多 1 次請求。兩季回填約 3,000 次請求，約 50 分鐘。
- 重試：逾時、5xx、429 以指數退避重試 3 次。
- 單筆失敗不中斷整批：記入 `ingest_run.errors`，結束時在終端機列出摘要；下次執行時會因為資料缺漏而自動補抓。
- 寫入前只驗證頂層 key 是否存在（例如 summary 必須有 `boxscore`），不解析內容。唯一的例外是 `/teams`：需要從中取出 30 隊 id，結構不符時視為該請求失敗，記入 errors 後繼續抓傷病與新聞。

### 8.3 失敗處理

| 情況 | 行為 |
|---|---|
| ingest 有請求失敗 | 繼續執行 dbt；`ingest_run.status = partial`；結束碼非 0 |
| `dbt run` 失敗 | 不執行 `dbt test`、不備份；`status = failed`；raw 不回滾 |
| `dbt test` 失敗 | 照常備份；`status = failed`；終端機顯示失敗的測試；raw 不回滾 |

## 9. 測試

| 對象 | 方式 |
|---|---|
| ESPN client（限速、重試、頂層 key 驗證） | pytest，使用錄製的真實回傳 fixture，不實際呼叫 API |
| raw 寫入、雜湊去重、可接續執行 | pytest，連到同一個容器中的測試用 database |
| 解析邏輯 | dbt test，使用 fixture 比賽資料 |
| 驗收 | 回填兩季後，與 sportsdataverse CSV 比對每位球員的出賽數與各項總計，輸出差異報告 |

dbt 測試項目：

- 基本：各模型業務 key 唯一、不可為空；`game_type` 只能是允許值。
- 一致性：每場比賽各隊球員 PTS 加總等於 `stg_games` 的該隊比分。此 test 的 severity 為 `warn`：ESPN 可能漏掉某位球員的成績（見 6.1 的無 id 列），球員加總會少於比分，只以警告呈現而不使 `nba update` 失敗。
- 合理性：`fgm ≤ fga`、`tpm ≤ fgm`、`tpa ≤ fga`、`ftm ≤ fta`。

## 10. 維運

- `docker-compose.yml`：`postgres:17`，host port `55432`，具名 volume `nba_pg_data`。
- `.env`：PG 連線資訊、ESPN base URL、`ESPN_CORE_BASE_URL`（core API）；只 commit `.env.example`。
- `backups/`、`venv/`、`.env` 加入 `.gitignore`。
- README 必須寫明：
  - `docker compose down -v` 會刪除 volume，傷病與新聞快照**無法從 ESPN 補回**。
  - 如何從 `backups/` 還原。

## 11. 不在本期範圍

- launchd 排程（下一步再接）
- 分析引擎：G-score、勝率模擬、拍賣估價等（後續子專案）
- Yahoo 位置資格
- 新秀排名、歷史新聞回補（例如 RotoWire）
- 季後賽統計進入 mart（raw 與 staging 會保留）
