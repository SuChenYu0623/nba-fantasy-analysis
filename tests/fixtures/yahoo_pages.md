# Yahoo 頁面實測事實（2026-11-09 實地開頁）

聯盟 id 51107，我隊 teamId = 12（IU 信徒）。Task 3 寫 `ingest/yahoo_matchup.js` 時把這四點抄進檔頭註解。

## fixture

- `yahoo_matchup.html`：第 3 週（已結束）對戰頁，`matchup?week=3&mid1=12`，已移除 script/style 與帳號資訊
- `yahoo_matchup_current.html`：第 4 週（本週，賽前）對戰頁，所有統計都是 `-`，`-/-`
- `yahoo_startingrosters_date.html`：名單頁，2026-11-09 被選中

## 1. 對戰頁 URL

`https://basketball.fantasysports.yahoo.com/nba/51107/matchup?week=<n>&mid1=<teamId>`

- `mid1` 是我隊 teamId（`yahoo_rosters.js` 回傳的 `teamId`，我隊是 12）；對手由 Yahoo 依賽程決定，不用帶 `mid2`
- 不帶任何參數 `.../matchup` 預設就是我隊本週對戰（實測得到第 4 週）
- 頁面內的連結會補 `mid2=<對手 teamId>` 與 `date=totals|YYYY-MM-DD`（見下）；`date=totals` 是整週合計，也是預設
- 帶 `date=YYYY-MM-DD` 會顯示當天的數字，但頁面頂端的比分表仍是整週合計（第 3 週 `date=2026-11-02` 的 Datatable 與整週相同）

## 2. 週次顯示位置

- `#matchup_selectlist_nav`（`span.Flyoutselectbox`）：屬性 `title="Week 4"`，內部 `span.flyout-title` 文字也是 `Week 4`；前後週連結是 `a.Js-prev` / `a.Js-next`（`?week=3&module=matchup&mid1=12`）
- Yahoo 的週次與 `league/weeks.csv` 的 `week` 一致：Yahoo Week 3 = 11/2–11/8、Week 4 = 11/9–11/15（日期 tab 為 `Mon 11/2` ... `Sun 11/8`）
- 日期 tab：`.moduletabs ul.Nav-h li.Navitem`，`Selected` 是目前選中，第一個是 Totals

## 3. 統計表結構

選擇器：`table.Datatable`（頁面上 class 含 `Datatable Ta-center` 的唯一一張；其餘 `#statTable0` / `#statTable1` 是兩隊球員明細，不要用）。

- `thead th` 16 欄：`Team, FGM/A*, FG%, FTM/A*, FT%, 3PTM, 3PTA*, 3PT%, PTS, REB, AST, ST, BLK, TO, DD`，最後一欄是空表頭，放該隊贏的類別數（`td` 內 `.Fw-b`）
- `tbody tr` 兩列：第一列是我隊（`mid1`），第二列是對手
- 每列 `td` 依序（索引從 0）：
  0 隊名（`td` 內 `a[href$="/<teamId>"]`，文字為隊名，href 有 teamId）
  1 FGM/A（`241/504`）
  2 FG%（`.478`）
  3 FTM/A
  4 FT%
  5 3PTM
  6 3PTA
  7 3PT%
  8 PTS
  9 REB
  10 AST
  11 ST
  12 BLK
  13 TO
  14 DD
  15 贏的類別數
- 每格的文字都在 `td > div` 內；贏的類別該格 class 含 `Bg-selected`
- 本週賽前（尚無比賽）全部是 `-`，`FGM/A`、`FTM/A` 是 `-/-`，贏的類別數 `0`；解析器必須處理
- 實測第 3 週最終：IU 信徒 241/504 .478 97/120 .808 103 243 .424 682 255 154 42 17 83 5（贏 9）；Phil Jackson 214/477 .449 79/104 .760 67 206 .325 574 233 143 40 21 74 4（贏 2）。使用者先前給的截圖數字（216/449 ...）與此不同，應是週中截圖，不是最終值
- 第 4 週對手是 玉蘭花（teamId 10）

## 4. Starting Rosters 顯示哪一天

- 日期導覽：`#datenav ul.Nav-h li.Navitem`，被選中的是 `li.Selected`，其 `a.Navtarget` 的 `href` 為 `/nba/51107/startingrosters?date=YYYY-MM-DD`，且帶 `title="Current Date"`（選中那天，不論是不是今天）。五個 tab：選中日前一天到後三天
- 頁面支援 `?date=YYYY-MM-DD`，不帶參數時 Yahoo 自己決定「今天」。實測：
  - 2026-11-09 台北 20:53（美西 11-09 04:53）開頁，預設選中 Mon Nov 9
  - 2026-11-06 台北 18:23（舊 fixture `yahoo_startingrosters.html`）預設選中 Fri Nov 6
- 台北 14:30 與 19:00 兩個時點無法同時回頭觀察。目前只證明：台北 18:23 與 20:53 預設日期都等於台北當天日期（美西時間還在同一天凌晨）。14:30 是否仍顯示台北當天、或仍停在前一天，沒有證據
- 要避開這個不確定性：解析器若需要特定日期，直接帶 `?date=YYYY-MM-DD`，不要依賴預設
