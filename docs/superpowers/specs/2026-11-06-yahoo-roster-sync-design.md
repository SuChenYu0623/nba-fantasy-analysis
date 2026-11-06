# Yahoo 聯盟名單自動同步 — 設計文件

- 日期：2026-11-06
- 狀態：草稿（待使用者核准）
- 修訂對象：`2026-10-03-waiver-trade-design.md`（C）§3.1 `league/rosters.csv` 由「人工維護」改為「每日排程自動同步，人工只處理例外」
- 範圍：只有 analysis repo（本 repo）。API 與 web 不變，它們讀的 `league.roster` 由現有的 `moves`／`matchup` 照舊覆寫。

## 1. 動機

`league/rosters.csv` 是 waiver、交易建議與每週對戰的輸入，但它的更新流程完全靠人：使用者開 Yahoo 的 Starting Rosters 頁、在 console 跑一段 JS 把 12 隊名單解析成 JSON、貼到對話裡，再由 Claude 把 Yahoo 名字對成 ESPN `player_id` 寫進 CSV 並 commit。聯盟幾乎每隔一兩天就有簽約丟人，這條鏈每次都要人在場。

目標：每天的排程自己把名單同步進專案並 commit，使用者不再開瀏覽器、不再貼 JSON。

## 2. 已排除的做法

- **Yahoo Fantasy Sports API**：使用條款把台灣居民排除在授權範圍外（與印度、日本並列），而且 2026 年 7 月起 Yahoo 取消自助開通，新舊 app 都收到 401/403、要另外申請審核。兩個條件疊著，放棄。
- **只抓頁面、仍由人貼 JSON**：沒有解決「人要在場」的問題。

## 3. 已確認的決策（使用者，2026-11-06）

| 決策 | 結論 |
|---|---|
| 終點 | 每天 cron 自己默默更新，使用者完全不用碰 |
| 抓取方式 | Playwright 操作瀏覽器抓 Starting Rosters 頁；用 Mac 上已安裝的系統 Chrome（`channel="chrome"`），不另外下載 Chromium |
| 登入 | 帳密放 `.env`，session 過期時自動登入。使用者的 Yahoo 帳號登入時沒有驗證碼或 app 確認 |
| 新依賴 | `playwright`（Python 套件）加進 `pyproject.toml` 的 dependencies |
| commit | 自動 commit，但嚴格只能執行這兩個指令：`git add league/rosters.csv`、`git commit -m "chore: update rosters.csv (日期 時:分)"`。其他檔案一律不碰，不 push |
| 每天一個 commit | 接受。Starting Rosters 頁顯示的是當天先發配置，非 IL 格位每天在換，所以內容幾乎每天都會變、每天都會 commit。格位照抓、不正規化，網頁顯示的格位資訊保留；簽約丟人在 diff 裡以整列新增／刪除區分 |

## 4. 我替使用者做的決定（使用者已看過概要）

1. **對不到名字就整次不寫檔。** 任何一個 Yahoo 球員對不到 ESPN `player_id`，就保留舊的 `rosters.csv`、不 commit，發 macOS 通知列出對不到的人。寧可用舊名單也不要寫錯名單。
2. **內容沒變就不 commit。** 新產出的 CSV 與現有檔案逐位元相同時不產生空 commit。
3. **名單同步失敗不中斷每日更新。** `daily_update.sh` 照常接著跑 `nba update`，用舊名單算；只多一則通知。
4. **commit 訊息的時間格式**：`chore: update rosters.csv (2026-11-06 13:30)`，台北當地時間、到分。
5. **Yahoo 是名單的唯一事實來源。** 同步時 `rosters.csv` 若有未 commit 的手動修改，會被 Yahoo 的現況覆蓋。使用者要改名單就去 Yahoo 改。
6. **暫存區有其他檔案時不 commit。** `git add` 之前先確認 index 裡沒有別的已暫存檔案；有的話只寫檔、不 commit，通知使用者。原因：`git commit` 會把所有已暫存的檔案一起送進去，違反「只能動 rosters.csv」。
7. **匯入期間的例外用別名檔處理。** Yahoo 與 ESPN 偶爾用不同稱呼（例如 Nic／Nicolas、Herb／Herbert、Cam／Cameron）。新增人工維護的 `league/yahoo_aliases.csv`，只放例外，程式不會自動寫它。
8. **沒有 `IL+`。** Yahoo 的 `IL+` 格位寫成 `IL`，與現有 `SLOTS` 一致；`UTIL` 寫成 `Util`。
9. **隊名改名時整次失敗。** 隊名是 `league/league.json`（`my_team`）與 `league/schedule.csv`（`team_a`／`team_b`）的 join key，這兩個檔不在同步範圍。Yahoo 抓到的 12 個隊名只要有一個不在 `schedule.csv` 裡（或 `my_team` 不在其中），就視為失敗、不寫檔，通知列出對不上的隊名；使用者手動改那兩個檔後下次就會過。原因：別隊改名若放行，`matchup` 會把那隊的對戰當「沒有排程」靜默略過。*（builder check 後補。）*
10. **瀏覽器段的實測順序。** 不需要瀏覽器的部分（對應、寫檔、commit）先做並用測試覆蓋；瀏覽器與登入的實測等使用者把 `.env` 的三個 Yahoo 值填好後，在這台機器上用真帳號跑。`--login` 情境需要使用者在場，排在最後。*（builder check 後補。）*

## 5. 流程

每天 `scripts/daily_update.sh` 在 `nba update` 之前執行 `venv/bin/nba sync-rosters`：

```
開瀏覽器（持久 profile） → 開 Starting Rosters 頁
  → 被導到登入頁？ → 用 .env 帳密登入 → 仍不在名單頁？ → 失敗：需要人工登入
  → 在頁面上執行解析 JS → 12 隊、每隊每格的 (隊名, 格位, Yahoo 球員 id, 球員名, 可守位置)
  → 每個球員對 ESPN player_id（§7）
  → 全部對到？ 否 → 失敗：列出對不到的人，不寫檔
  → 組成 CSV、用 load_league 的驗證規則檢查（12 隊、格位合法、player_id 存在且不重複）
  → 12 個隊名都在 schedule.csv 且含 my_team？ 否 → 失敗：列出對不上的隊名，不寫檔
  → 與現有檔案相同？ 是 → 結束（不 commit）
  → 寫檔 → index 乾淨？ 否 → 通知，不 commit
  → git add league/rosters.csv → git commit -m "chore: update rosters.csv (YYYY-MM-DD HH:MM)"
```

結束碼：成功（含「沒變化」）為 0，任何失敗為 1，並在 stdout 第一行印出可讀的原因。整次執行也以 `command = "sync-rosters"` 記進 `raw.ingest_run`（沿用 `start_run`／`finish_run`），失敗原因寫在 `errors`。

## 6. 瀏覽器

- **套件**：`playwright>=1.49`（Python）。安裝後不執行 `playwright install`，改用 `channel="chrome"` 指到系統的 Google Chrome。
- **profile**：`launch_persistent_context(user_data_dir=ROOT/".yahoo-profile", channel="chrome", headless=...)`。`.yahoo-profile/` 加進 `.gitignore`。這個 profile 只給這個功能用，不碰使用者平常的 Chrome 資料。
- **headless**：預設 headless。builder 實作時要用真的 Yahoo 帳號驗證 headless 能正常登入與載入名單頁；若 Yahoo 擋 headless，改成 headed（排程時會在螢幕上閃一個視窗）並在 README 說明。這個選擇留給 builder 依實測決定。
- **登入**：偵測條件為頁面 URL 落在 `login.yahoo.com`。Yahoo 登入是兩步（先帳號、再密碼）。登入後再導回名單頁；若仍不在名單頁，或出現驗證碼／「確認身分」頁，視為「需要人工登入」失敗。
- **人工救援**：`nba sync-rosters --login` 以 headed 模式開同一個 profile 並停在登入頁，等使用者在視窗裡登入完成（偵測到回到名單頁）後存檔結束。只有 Yahoo 跳驗證碼時才需要。
- **解析**：使用者現有的 console script（全文見附錄 A）存成 `ingest/yahoo_rosters.js`，透過 `page.evaluate` 執行，回傳 JSON。script 裡的 `console.table`、`copy()`、`window.__rosters`、`flat` 等 console 專用的部分拿掉，只留解析。回傳形狀：`[{teamId, teamName, players: [{slot, name, playerId, nbaTeam, eligiblePos: [...], injury, injuryCode, lastGame}]}]`；空格位的 `name` 為 `"(Empty)"`、`playerId` 為 `null`。本案只用 `teamName`、`slot`、`name`、`playerId`（即 §7 的 `yahoo_player_id`）、`eligiblePos`。
- **設定**（`.env`，並補進 `.env.example`）：
  - `YAHOO_USERNAME`、`YAHOO_PASSWORD`
  - `YAHOO_ROSTERS_URL`：目前為 `https://basketball.fantasysports.yahoo.com/nba/51107/startingrosters`，每季聯盟 id 會變，所以放 `.env` 不寫死。
- **逾時**：整個抓取（含登入）超過 120 秒視為失敗，避免卡住後面的 `nba update`。

## 7. 名字對應（Yahoo → ESPN `player_id`）

依序：

1. **別名檔** `league/yahoo_aliases.csv`（欄位：`yahoo_player_id`、`player_id`、`note`）。有列到就直接用，不做名字比對。
2. **正規化後精確比對** `mart.dim_player.display_name`。正規化：Unicode NFKD 後去掉組合字元（Şengün → Sengun、Dončić → Doncic）、轉小寫、去掉句點與連字號、空白壓成一個。Yahoo 名字與 ESPN 名字兩邊都正規化。
   - 恰好一筆：採用。
   - 多筆：只留 `on_current_roster` 為真的；仍多於一筆或零筆 → 視為對不到。
   - 零筆：對不到。
3. 對不到的人全部收集起來，一次列在失敗訊息裡（Yahoo id、Yahoo 名字、隊名），使用者可以直接把它們加進別名檔。

目前 `mart.dim_player` 在籍的 521 人名字沒有重複，現有 `rosters.csv` 的 173 人以這套規則應該全部對得到；builder 要實際跑一次驗證。

## 8. CSV 內容

欄位與順序不變：`team,player_id,name,yahoo_positions,slot`。

| 欄位 | 來源 |
|---|---|
| `team` | Yahoo 頁面上的隊名，原樣 |
| `player_id` | §7 對到的 ESPN id |
| `name` | Yahoo 的球員名，原樣（含重音，與現行做法一致） |
| `yahoo_positions` | Yahoo 的可守位置，逗號連接（例如 `SG,SF,PF`），不含 Util／IL |
| `slot` | Yahoo 格位，`IL+` → `IL`、`UTIL` → `Util`；不在 `SLOTS` 內 → 失敗 |

列序：頁面上的隊伍順序，隊內依頁面格位順序。空格位（`(Empty)`）略過。輸出用 UTF-8（無 BOM）、`\n` 換行、只在含逗號時加雙引號，與 pandas `to_csv` 預設一致，這樣沒變化時能逐位元相同。

寫檔前先用 `analysis.league.load_league` 的規則驗證（它需要 `known_players`，從 `mart.dim_player` 取）；驗證不過視為失敗、不寫檔。

## 9. `daily_update.sh` 的改動

在既有的「確認 db 容器在跑」之後、`nba update` 之前加一段：

```
venv/bin/nba sync-rosters
sync_code=$?
[ $sync_code -ne 0 ] && notify "名單同步失敗（結束碼 $sync_code），請看 log"
venv/bin/nba update
```

- 兩段的輸出都進同一個每日 log。
- script 的結束碼仍沿用 `nba update`；名單同步失敗只通知，不改變結束碼（使用者決定 §4.3）。
- `notify` 的標題改成通用的「NBA 每日更新」，訊息內容區分是名單同步還是 update 失敗。
- crontab 不用改。（註：目前使用者 crontab 裝的是 14:30，README 寫 13:30；不在本案範圍，但 README 要改成與實際一致由使用者決定。）

## 10. 文件

- README：
  - `nba update` 那段前面加 `nba sync-rosters` 的說明（做什麼、`.env` 需要哪些值、`--login` 何時用、別名檔怎麼填）。
  - §名單那段「名單有異動時直接修改並 commit」改成「每日排程自動同步；要改名單去 Yahoo 改；對不到的人加進 `league/yahoo_aliases.csv`」。
  - `.env.example` 補三個 Yahoo 變數（值留空或範例）。
- C spec §3.1 加一行註記指到本文件。

## 11. 測試重點

- **解析**：builder 用真帳號抓一次名單頁，把 HTML 存成 `tests/fixtures/yahoo_startingrosters.html`，用 Playwright 開本地檔案跑 `yahoo_rosters.js`，驗證 12 隊、格位、位置、空格位略過、`IL+`／`UTIL` 轉換。
- **對應**：以假的 `dim_player` 資料測：重音、`Jr.`、別名檔優先、多筆時以在籍為準、對不到時整批列出且不寫檔。
- **寫檔與 commit**：在暫存目錄 `git init` 測：內容相同不 commit；有變化時只有 `rosters.csv` 進 commit、訊息格式正確；index 已有其他檔案時不 commit；其他 dirty 檔案不受影響。
- **登入流程**不做自動測試，builder 手動跑完整一次（session 有效、session 失效自動登入、`--login`）並把結果寫在 PR 描述。

## 12. 留給 builder 的部分

- 模組切法（建議 `ingest/yahoo_rosters.py` 一個檔，browser／match／write／commit 分函式）。
- headless 或 headed（§6，依實測）。
- 登入頁元素的選擇器、等待策略。
- `load_league` 的 `known_players` 要不要擴成所有 `dim_player`（不只在籍）：對應規則只會產生 `dim_player` 內的 id，兩者都可。
- 通知文字的措辭。

## 附錄 A：使用者現有的 console script（2026-11-06 原文）

在 `https://basketball.fantasysports.yahoo.com/nba/51107/startingrosters` 的 Chrome console 執行。`ingest/yahoo_rosters.js` 以此為底，只留 `teams` 的解析與回傳。

```js
(() => {
  const teams = [...document.querySelectorAll('table[id^="Tst-team-"]')].map(table => {
    const wrap = table.parentElement;
    const teamLink = wrap.querySelector('p a[href*="/nba/"]');
    const teamName = teamLink?.textContent.trim() ?? '';
    const teamId = teamLink?.getAttribute('href')?.split('/').pop() ?? '';

    const players = [...table.querySelectorAll('tbody tr')].map(tr => {
      const slot = tr.querySelector('td.pos')?.textContent.trim() ?? '';
      const nameEl = tr.querySelector('a.name');

      // 空位
      if (!nameEl) {
        return { slot, name: '(Empty)', playerId: null, nbaTeam: null,
                 eligiblePos: [], injury: null, injuryCode: null, lastGame: null };
      }

      // "PHI - PG,SG" → 球隊 + 可守位置
      const teamPos = tr.querySelector('.ysf-player-name .D-b .Fz-xxs')?.textContent.trim() ?? '';
      const [nbaTeam = '', posStr = ''] = teamPos.split(' - ');

      // 傷病：O / D / Q / GTD / INJ ...
      const injEl = tr.querySelector('.ysf-player-status span[title]');

      return {
        slot,                                         // 陣容格位 PG/SG/G/SF/PF/F/C/Util/BN/IL
        name: nameEl.getAttribute('title') || nameEl.textContent.trim(),
        playerId: nameEl.dataset.ysPlayerid,
        nbaTeam,
        eligiblePos: posStr ? posStr.split(',') : [],
        injury: injEl?.getAttribute('title') ?? null, // Out / Doubtful / Questionable
        injuryCode: injEl?.textContent.trim() ?? null,
        lastGame: tr.querySelector('.ysf-game-status a')?.textContent.trim() || null,
      };
    });

    return { teamId, teamName, players };
  });

  // 攤平成表格方便看
  const flat = teams.flatMap(t =>
    t.players.map(p => ({
      team: t.teamName,
      slot: p.slot,
      name: p.name,
      nbaTeam: p.nbaTeam,
      pos: p.eligiblePos.join(','),
      injury: p.injury ?? '',
    }))
  );
  console.table(flat);

  // 只看有傷病的
  console.log('傷病名單：');
  console.table(flat.filter(r => r.injury));

  copy(JSON.stringify(teams, null, 2)); // Chrome console 內建，複製到剪貼簿
  console.log(`已解析 ${teams.length} 隊、${flat.length} 筆，JSON 已複製到剪貼簿`);
  window.__rosters = teams; // 之後可直接在 console 用 __rosters 取用
  return teams;
})();
```
