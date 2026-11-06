# Yahoo 聯盟名單自動同步 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 每日排程用 Playwright 抓 Yahoo Starting Rosters 頁，把 12 隊名單對成 ESPN `player_id` 寫進 `league/rosters.csv` 並自動 commit；使用者不再手動更新名單。

**Architecture:**
- 新模組 `ingest/yahoo_rosters.py`：瀏覽器抓取（Playwright + 系統 Chrome、持久 profile、自動登入）、Yahoo 列 → CSV 列的轉換、名字對應、驗證、寫檔與 commit，各自獨立函式；`sync()` 串起來並記進 `raw.ingest_run`。
- 解析邏輯是使用者的 console script（spec 附錄 A）存成 `ingest/yahoo_rosters.js`，由 `page.evaluate` 執行。
- 新 CLI `nba sync-rosters [--login]`；`scripts/daily_update.sh` 在 `nba update` 前呼叫，失敗只通知不中斷。

**Tech Stack:** Python 3.12、Playwright（`channel="chrome"`）、psycopg、pandas、typer、pytest

**Spec:** `docs/superpowers/specs/2026-11-06-yahoo-roster-sync-design.md`

## Global Constraints

- commit message、code comment 用繁體中文（台灣用語），技術術語保持原文。commit 結尾加 `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`。
- 唯一新依賴：`playwright>=1.49`（spec §3）。不執行 `playwright install`，瀏覽器用 `channel="chrome"`（spec §6）。
- 自動 commit 嚴格只有兩個指令：`git add league/rosters.csv`、`git commit -m "chore: update rosters.csv (YYYY-MM-DD HH:MM)"`，台北當地時間到分；不 push（spec §3、§4.4）。
- index 裡有其他已暫存檔案時不 commit（spec §4.6）。
- 任何一個球員對不到、任何一個隊名對不上、驗證不過 → 不寫檔、結束碼 1（spec §4.1、§4.9）。
- 內容逐位元相同 → 不寫檔、不 commit、結束碼 0（spec §4.2）。
- CSV：欄位 `team,player_id,name,yahoo_positions,slot`；UTF-8 無 BOM、`\n` 換行、只在含逗號時加雙引號（spec §8）。
- 格位：`IL+` → `IL`、`UTIL` → `Util`；不在 `analysis.league.SLOTS` 內 → 失敗（spec §4.8、§8）。
- 名字正規化：NFKD 去組合字元、小寫、去句點與連字號、空白壓成一個（spec §7）。
- `.env` 新增 `YAHOO_USERNAME`、`YAHOO_PASSWORD`、`YAHOO_ROSTERS_URL`；`.yahoo-profile/` 進 `.gitignore`（spec §6）。
- 改 code 的同一個 commit 內同步更新描述失真的文件（README、`.env.example`、C spec §3.1 註記）。
- 測試指令：`venv/bin/python -m pytest -q`（DB 測試需要 docker compose 的 db 在執行）。

## Review Focus

1. Yahoo 球員名含 `Jr.`／`III`／連字號（Jaren Jackson Jr.、Shai Gilgeous-Alexander）：兩邊正規化後仍要對得到 → Task 3 測試。
2. 同一個 Yahoo 球員出現在兩隊（頁面快取異常）或同隊重複列：`load_league` 的 `player_id` 重複檢查要擋下來、不寫檔 → Task 4 測試。
3. 頁面只抓到部分隊伍（載入到一半就 evaluate）：隊數不是 12 → 失敗不寫檔 → Task 4 測試。
4. `rosters.csv` 已有未 commit 的手動修改、或工作樹有其他 dirty 檔：同步覆蓋 `rosters.csv`，其他檔案不進 commit → Task 5 測試。
5. 同步成功但 `raw.ingest_run` 記錄失敗（DB 斷線）：結束碼仍反映同步結果、不吞掉例外 → Task 6 以 `conn` 為真 DB 測成功路徑；失敗路徑由 `_run` 既有的 `BaseException` 處理涵蓋。

---

### Task 1: 依賴、設定與檔案骨架

**Files:**
- Modify: `pyproject.toml`（dependencies 加 `"playwright>=1.49"`）
- Modify: `ingest/config.py`（`Settings` 加三個 Yahoo 欄位）
- Modify: `.env.example`、`.gitignore`
- Create: `league/yahoo_aliases.csv`（只有表頭 `yahoo_player_id,player_id,note`）
- Test: `tests/test_ingest_config.py`

**Interfaces:**
- Produces: `Settings.yahoo_username: str`、`Settings.yahoo_password: str`、`Settings.yahoo_rosters_url: str`，環境變數不存在時為 `""`（其他指令不需要這三個值，不能因為沒填就壞掉）。

- [ ] **Step 1: Write the failing test**

```python
def test_yahoo_settings_default_to_empty(monkeypatch):
    for key in ("YAHOO_USERNAME", "YAHOO_PASSWORD", "YAHOO_ROSTERS_URL"):
        monkeypatch.delenv(key, raising=False)
    s = load_settings()
    assert (s.yahoo_username, s.yahoo_password, s.yahoo_rosters_url) == ("", "", "")


def test_yahoo_settings_read_env(monkeypatch):
    monkeypatch.setenv("YAHOO_USERNAME", "u")
    monkeypatch.setenv("YAHOO_PASSWORD", "p")
    monkeypatch.setenv("YAHOO_ROSTERS_URL", "https://example.test/r")
    s = load_settings()
    assert (s.yahoo_username, s.yahoo_password, s.yahoo_rosters_url) == ("u", "p", "https://example.test/r")
```

注意 `load_settings()` 會呼叫 `load_dotenv()`；它不覆蓋已存在的環境變數，但第一個測試要在 `.env` 已填 Yahoo 值的機器上也能過：用 `monkeypatch.setattr("ingest.config.load_dotenv", lambda: None)`。

- [ ] **Step 2: Run test to verify it fails**

Run: `venv/bin/python -m pytest tests/test_ingest_config.py -v`
Expected: FAIL，`Settings` 沒有 `yahoo_username`

- [ ] **Step 3: 加欄位、依賴與檔案**

- `Settings` 加 `yahoo_username`、`yahoo_password`、`yahoo_rosters_url`（`str`），`load_settings` 用 `env.get(key, "")`。
- `pyproject.toml` dependencies 加 `"playwright>=1.49"`，執行 `venv/bin/pip install -e .`。
- `.env.example` 加三行（`YAHOO_USERNAME=`、`YAHOO_PASSWORD=`、`YAHOO_ROSTERS_URL=https://basketball.fantasysports.yahoo.com/nba/51107/startingrosters`）。
- `.gitignore` 加 `.yahoo-profile/`。
- 建 `league/yahoo_aliases.csv`，內容只有表頭。

- [ ] **Step 4: Run test to verify it passes**

Run: `venv/bin/python -m pytest tests/test_ingest_config.py -v`
Expected: PASS；`venv/bin/python -c "import playwright"` 不報錯

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml ingest/config.py .env.example .gitignore league/yahoo_aliases.csv tests/test_ingest_config.py
git commit -m "chore: 加入 playwright 依賴與 Yahoo 名單同步的設定欄位"
```

---

### Task 2: Yahoo 列轉換與名字正規化

**Files:**
- Create: `ingest/yahoo_rosters.py`
- Test: `tests/test_ingest_yahoo_rosters.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class YahooRow: team: str; yahoo_player_id: str; name: str; positions: str; slot: str`
  - `class RosterSyncError(Exception)`：訊息第一行是可讀原因，後面每行一個細項；所有「失敗不寫檔」的情況都拋這個。
  - `to_rows(teams: list[dict]) -> list[YahooRow]`：輸入是 spec §6 的 JSON 形狀；略過 `playerId is None` 的空格位；`slot` 經 `IL+`→`IL`、`UTIL`→`Util` 後不在 `SLOTS` 內 → `RosterSyncError`；`positions` 為 `",".join(eligiblePos)`；順序依輸入。
  - `normalize_name(name: str) -> str`

- [ ] **Step 1: Write the failing tests**

```python
def yahoo_team(name, players):
    return {"teamId": "1", "teamName": name, "players": players}

def yahoo_player(slot, name, pid="100", pos=("PG", "SG")):
    return {"slot": slot, "name": name, "playerId": pid, "nbaTeam": "PHI",
            "eligiblePos": list(pos), "injury": None, "injuryCode": None, "lastGame": None}

EMPTY = {"slot": "BN", "name": "(Empty)", "playerId": None, "nbaTeam": None,
         "eligiblePos": [], "injury": None, "injuryCode": None, "lastGame": None}

def test_to_rows_skips_empty_and_maps_slots():
    rows = to_rows([yahoo_team("T", [yahoo_player("IL+", "A", "1"), yahoo_player("UTIL", "B", "2"), EMPTY])])
    assert [(r.slot, r.name, r.positions) for r in rows] == [("IL", "A", "PG,SG"), ("Util", "B", "PG,SG")]
    assert rows[0].team == "T" and rows[0].yahoo_player_id == "1"

def test_to_rows_rejects_unknown_slot():
    with pytest.raises(RosterSyncError, match="slot"):
        to_rows([yahoo_team("T", [yahoo_player("NA", "A")])])

@pytest.mark.parametrize("raw, expected", [
    ("Alperen Şengün", "alperen sengun"),
    ("Luka Dončić", "luka doncic"),
    ("Jaren Jackson Jr.", "jaren jackson jr"),
    ("Shai Gilgeous-Alexander", "shai gilgeousalexander"),
    ("  Nic   Claxton ", "nic claxton"),
])
def test_normalize_name(raw, expected):
    assert normalize_name(raw) == expected
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python -m pytest tests/test_ingest_yahoo_rosters.py -v`
Expected: FAIL，`ingest.yahoo_rosters` 不存在

- [ ] **Step 3: 實作 `YahooRow`、`RosterSyncError`、`to_rows`、`normalize_name`**

`normalize_name`：`unicodedata.normalize("NFKD", name)` 後去掉 `unicodedata.combining(c)` 的字元 → `casefold()` → 刪掉 `.` 與 `-` → `" ".join(s.split())`。

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/test_ingest_yahoo_rosters.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add ingest/yahoo_rosters.py tests/test_ingest_yahoo_rosters.py
git commit -m "feat: Yahoo 名單列轉換與球員名字正規化"
```

---

### Task 3: 名字對應（Yahoo → ESPN player_id）

**Files:**
- Modify: `ingest/yahoo_rosters.py`
- Test: `tests/test_ingest_yahoo_rosters.py`

**Interfaces:**
- Consumes: Task 2 的 `YahooRow`、`normalize_name`、`RosterSyncError`。
- Produces:
  - `@dataclass(frozen=True) class CatalogPlayer: player_id: str; display_name: str; on_current_roster: bool`
  - `@dataclass(frozen=True) class RosterRow: team: str; player_id: str; name: str; yahoo_positions: str; slot: str`（欄位順序即 CSV 欄位順序）
  - `load_aliases(path: Path) -> dict[str, str]`：`yahoo_player_id → player_id`；檔案不存在回傳 `{}`。
  - `load_catalog(conn) -> list[CatalogPlayer]`：`SELECT player_id, display_name, on_current_roster FROM mart.dim_player WHERE display_name IS NOT NULL`。
  - `match_players(rows: list[YahooRow], catalog: list[CatalogPlayer], aliases: dict[str, str]) -> list[RosterRow]`：規則依 spec §7；對不到的全部收集後一次拋 `RosterSyncError`，每個細項格式 `"{team}: {name} (yahoo {yahoo_player_id})"`。`name` 欄為 Yahoo 原名。

- [ ] **Step 1: Write the failing tests**

```python
def yrow(name, pid="y1", team="T", slot="BN", positions="PG"):
    return YahooRow(team, pid, name, positions, slot)

def cat(pid, name, active=True):
    return CatalogPlayer(pid, name, active)

def test_match_exact_after_normalization():
    out = match_players([yrow("Alperen Şengün"), yrow("Jaren Jackson Jr.", "y2")],
                        [cat("1", "Alperen Sengun"), cat("2", "Jaren Jackson Jr.")], {})
    assert [(r.player_id, r.name) for r in out] == [("1", "Alperen Şengün"), ("2", "Jaren Jackson Jr.")]
    assert out[0] == RosterRow("T", "1", "Alperen Şengün", "PG", "BN")

def test_match_alias_wins_over_name():
    out = match_players([yrow("Nic Claxton", "y9")], [cat("5", "Nicolas Claxton")], {"y9": "5"})
    assert out[0].player_id == "5"

def test_match_prefers_current_roster_when_names_collide():
    out = match_players([yrow("Jalen Johnson")], [cat("1", "Jalen Johnson", False), cat("2", "Jalen Johnson", True)], {})
    assert out[0].player_id == "2"

def test_match_collects_all_unmatched_and_raises():
    with pytest.raises(RosterSyncError) as exc:
        match_players([yrow("Nobody One", "y1"), yrow("Jalen Johnson", "y2"), yrow("Nobody Two", "y3", team="U")],
                      [cat("1", "Jalen Johnson", True), cat("2", "Jalen Johnson", True)], {})
    text = str(exc.value)
    assert "T: Nobody One (yahoo y1)" in text and "T: Jalen Johnson (yahoo y2)" in text and "U: Nobody Two (yahoo y3)" in text

def test_load_aliases(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("yahoo_player_id,player_id,note\n6153,4066636,Nic/Nicolas\n")
    assert load_aliases(p) == {"6153": "4066636"}
    assert load_aliases(tmp_path / "missing.csv") == {}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python -m pytest tests/test_ingest_yahoo_rosters.py -v -k "match or aliases"`
Expected: FAIL，名稱未定義

- [ ] **Step 3: 實作 `CatalogPlayer`、`RosterRow`、`load_aliases`、`load_catalog`、`match_players`**

`match_players` 先把 catalog 依 `normalize_name(display_name)` 建成 `dict[str, list[CatalogPlayer]]`，每列依序：別名 → 正規化名字查表 → 多筆時過濾 `on_current_roster` → 恰好一筆才採用。

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/test_ingest_yahoo_rosters.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add ingest/yahoo_rosters.py tests/test_ingest_yahoo_rosters.py
git commit -m "feat: Yahoo 球員對應 ESPN player_id（別名檔優先、正規化精確比對）"
```

---

### Task 4: CSV 輸出與驗證

**Files:**
- Modify: `ingest/yahoo_rosters.py`
- Test: `tests/test_ingest_yahoo_rosters.py`

**Interfaces:**
- Consumes: Task 3 的 `RosterRow`；`analysis.league.load_league`、`ROSTER_COLUMNS`、`LeagueError`。
- Produces:
  - `render_csv(rows: list[RosterRow]) -> str`：表頭 + 每列，`csv.writer` 預設 `QUOTE_MINIMAL`、`lineterminator="\n"`。
  - `validate_csv(text: str, league_path: Path, schedule_path: Path, known_players: set[str]) -> None`：把 `text` 寫到暫存檔後呼叫 `load_league(tmp, league_path, known_players)`；`LeagueError` 轉成 `RosterSyncError`；再檢查 CSV 裡的每個隊名都出現在 `schedule_path` 的 `team_a`／`team_b`（`pd.read_csv(..., dtype=str)`），缺的列成 `RosterSyncError`，細項為隊名。

- [ ] **Step 1: Write the failing tests**

```python
def rrow(team, pid, name="P", pos="SF,PF", slot="BN"):
    return RosterRow(team, pid, name, pos, slot)

def test_render_csv_quotes_only_commas():
    text = render_csv([rrow("IU 信徒", "1", "Alperen Şengün", "PF,C", "C"), rrow("T", "2", "B", "C", "IL")])
    assert text == 'team,player_id,name,yahoo_positions,slot\nIU 信徒,1,Alperen Şengün,"PF,C",C\nT,2,B,C,IL\n'

def league_files(tmp_path, teams):
    (tmp_path / "league.json").write_text(json.dumps({"my_team": teams[0]}, ensure_ascii=False))
    sched = "season,week,team_a,team_b\n" + "".join(f"2027,1,{a},{b}\n" for a, b in zip(teams[::2], teams[1::2]))
    (tmp_path / "schedule.csv").write_text(sched)
    return tmp_path / "league.json", tmp_path / "schedule.csv"

TEAMS = [f"T{i}" for i in range(12)]

def twelve():
    return [rrow(t, str(i)) for i, t in enumerate(TEAMS)]

def test_validate_passes_for_well_formed_csv(tmp_path):
    validate_csv(render_csv(twelve()), *league_files(tmp_path, TEAMS), set(map(str, range(12))))

def test_validate_rejects_duplicate_player(tmp_path):
    rows = twelve() + [rrow("T0", "1")]
    with pytest.raises(RosterSyncError, match="duplicates"):
        validate_csv(render_csv(rows), *league_files(tmp_path, TEAMS), set(map(str, range(12))))

def test_validate_rejects_partial_page(tmp_path):
    with pytest.raises(RosterSyncError, match="12 teams"):
        validate_csv(render_csv(twelve()[:7]), *league_files(tmp_path, TEAMS), set(map(str, range(12))))

def test_validate_rejects_team_missing_from_schedule(tmp_path):
    rows = twelve()[:-1] + [rrow("Renamed", "11")]
    league, sched = league_files(tmp_path, TEAMS)
    with pytest.raises(RosterSyncError) as exc:
        validate_csv(render_csv(rows), league, sched, set(map(str, range(12))))
    assert "Renamed" in str(exc.value)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python -m pytest tests/test_ingest_yahoo_rosters.py -v -k "render or validate"`
Expected: FAIL，名稱未定義

- [ ] **Step 3: 實作 `render_csv`、`validate_csv`**

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/test_ingest_yahoo_rosters.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add ingest/yahoo_rosters.py tests/test_ingest_yahoo_rosters.py
git commit -m "feat: 名單 CSV 輸出與寫檔前驗證（含隊名對 schedule.csv）"
```

---

### Task 5: 寫檔與 commit

**Files:**
- Modify: `ingest/yahoo_rosters.py`
- Test: `tests/test_ingest_yahoo_rosters.py`

**Interfaces:**
- Produces:
  - `write_and_commit(root: Path, text: str, now: datetime) -> str`：回傳 `"unchanged"`、`"committed"` 或 `"written_not_committed"`。
    - `root / "league" / "rosters.csv"` 現有內容（`read_text(encoding="utf-8")`）等於 `text` → 不寫、回傳 `"unchanged"`。
    - 否則寫檔（`encoding="utf-8"`，無 BOM）。
    - `git diff --cached --name-only`（cwd=root）非空 → 回傳 `"written_not_committed"`。
    - 否則依序執行 `git add league/rosters.csv`、`git commit -m "chore: update rosters.csv (YYYY-MM-DD HH:MM)"`（`now.strftime("%Y-%m-%d %H:%M")`），`subprocess.run(..., check=True, capture_output=True)`；回傳 `"committed"`。

- [ ] **Step 1: Write the failing tests**

`git()` 與 `repo()` 放在 `tests/support.py`（Task 6 也會用），測試從那裡 import。

```python
def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout

def repo(tmp_path, content="team,player_id,name,yahoo_positions,slot\nT,1,A,PG,BN\n"):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "t@example.test"); git(tmp_path, "config", "user.name", "t")
    (tmp_path / "league").mkdir()
    (tmp_path / "league" / "rosters.csv").write_text(content, encoding="utf-8")
    (tmp_path / "other.txt").write_text("x")
    git(tmp_path, "add", "."); git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path

NOW = datetime(2026, 11, 6, 13, 30)
NEW = "team,player_id,name,yahoo_positions,slot\nT,2,B,PG,BN\n"

def test_unchanged_content_is_not_committed(tmp_path):
    root = repo(tmp_path)
    assert write_and_commit(root, (root / "league" / "rosters.csv").read_text(), NOW) == "unchanged"
    assert git(root, "rev-list", "--count", "HEAD").strip() == "1"

def test_changed_content_commits_only_rosters(tmp_path):
    root = repo(tmp_path)
    (root / "other.txt").write_text("dirty")
    assert write_and_commit(root, NEW, NOW) == "committed"
    assert git(root, "log", "-1", "--format=%s").strip() == "chore: update rosters.csv (2026-11-06 13:30)"
    assert git(root, "show", "--name-only", "--format=", "HEAD").split() == ["league/rosters.csv"]
    assert git(root, "status", "--porcelain").strip() == " M other.txt"

def test_staged_files_block_commit_but_file_is_written(tmp_path):
    root = repo(tmp_path)
    (root / "other.txt").write_text("staged"); git(root, "add", "other.txt")
    assert write_and_commit(root, NEW, NOW) == "written_not_committed"
    assert (root / "league" / "rosters.csv").read_text() == NEW
    assert git(root, "rev-list", "--count", "HEAD").strip() == "1"

def test_manual_edits_are_overwritten(tmp_path):
    root = repo(tmp_path)
    (root / "league" / "rosters.csv").write_text("manual")
    assert write_and_commit(root, NEW, NOW) == "committed"
    assert (root / "league" / "rosters.csv").read_bytes() == NEW.encode()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python -m pytest tests/test_ingest_yahoo_rosters.py -v -k "commit or overwritten"`
Expected: FAIL，`write_and_commit` 未定義

- [ ] **Step 3: 實作 `write_and_commit`**

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/test_ingest_yahoo_rosters.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add ingest/yahoo_rosters.py tests/support.py tests/test_ingest_yahoo_rosters.py
git commit -m "feat: 名單檔寫入與限定 rosters.csv 的自動 commit"
```

---

### Task 6: `sync()` 與 CLI `nba sync-rosters`

**Files:**
- Modify: `ingest/yahoo_rosters.py`、`ingest/cli.py`
- Test: `tests/test_ingest_yahoo_sync.py`

**Interfaces:**
- Consumes: Task 2–5 全部；`ingest.load.start_run`／`finish_run`；`analysis.cli.ROOT`、`LEAGUE_PATH`、`SCHEDULE_PATH`。
- Produces:
  - `ALIASES_PATH = ROOT / "league" / "yahoo_aliases.csv"`、`PROFILE_DIR = ROOT / ".yahoo-profile"`
  - `@dataclass class SyncResult: status: str; result: str; players: int; errors: list[str]`：`status` 為 `"success"`／`"failed"`；`result` 為 Task 5 的三種字串或 `"failed"`。
  - `sync(conn, settings: Settings, root: Path, fetch: Callable[[Settings], list[dict]], catalog: Callable[[Any], list[CatalogPlayer]] = load_catalog, now: Callable[[], datetime] = datetime.now) -> SyncResult`：
    1. `start_run(conn, "sync-rosters", {"url": settings.yahoo_rosters_url})`，`conn.commit()`。
    2. `players = catalog(conn)` 一次；依序 `fetch` → `to_rows` → `match_players(rows, players, load_aliases(root/"league"/"yahoo_aliases.csv"))` → `render_csv` → `validate_csv(text, root/"league"/"league.json", root/"league"/"schedule.csv", {c.player_id for c in players})` → `write_and_commit(root, text, now())`。
    3. `RosterSyncError`（含 fetch 拋出的）→ `status="failed"`，`errors=[str(exc)]`；其他例外照 `_run` 的慣例記 `repr(exc)` 後重新拋出。
    4. `finish_run(conn, run_id, status, {"players": n}, [{"table": "rosters", "key": None, "url": url, "error": e} for e in errors], {"rosters": {"result": result}})`，`conn.commit()`。
  - CLI：`@app.command("sync-rosters") def sync_rosters(login: bool = typer.Option(False, "--login", help="以有畫面的視窗開啟登入頁，等使用者登入完成後存下 session"))`。`--login` 呼叫 Task 8 的 `interactive_login(settings)` 後結束；否則 `sync(conn, settings, ROOT, fetch_rosters)`，stdout 第一行印 `result` 或失敗原因，`raise typer.Exit(0 if status == "success" else 1)`。`settings.yahoo_rosters_url` 為空時直接印「.env 缺 YAHOO_ROSTERS_URL」並 Exit(1)。

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_ingest_yahoo_sync.py — 用 conftest 的 conn（真 DB，只用到 raw.ingest_run）
TEAMS = [f"T{i}" for i in range(12)]

def page(teams=TEAMS):
    return [{"teamId": str(i), "teamName": t, "players": [
        {"slot": "PG", "name": f"Player {i}", "playerId": f"y{i}", "nbaTeam": "X",
         "eligiblePos": ["PG"], "injury": None, "injuryCode": None, "lastGame": None}]} for i, t in enumerate(teams)]

def catalog(_conn):
    return [CatalogPlayer(str(i), f"Player {i}", True) for i in range(12)]

def project(tmp_path):
    root = repo(tmp_path)  # tests/support.py 的 repo()、git()
    (root / "league" / "league.json").write_text(json.dumps({"my_team": "T0"}))
    (root / "league" / "schedule.csv").write_text("season,week,team_a,team_b\n" + "".join(
        f"2027,1,{a},{b}\n" for a, b in zip(TEAMS[::2], TEAMS[1::2])))
    git(root, "add", "."); git(root, "commit", "-q", "-m", "league")
    return root

def test_sync_success_commits_and_records_run(conn, settings, tmp_path):
    root = project(tmp_path)
    res = sync(conn, settings, root, fetch=lambda s: page(), catalog=catalog, now=lambda: datetime(2026, 11, 6, 13, 30))
    assert (res.status, res.result, res.players) == ("success", "committed", 12)
    row = conn.execute("SELECT command, status, counts, args FROM raw.ingest_run ORDER BY id DESC LIMIT 1").fetchone()
    assert row[0] == "sync-rosters" and row[1] == "success" and row[2]["players"] == 12 and row[3]["rosters"]["result"] == "committed"
    assert git(root, "log", "-1", "--format=%s").strip() == "chore: update rosters.csv (2026-11-06 13:30)"

def test_sync_unmatched_player_fails_without_writing(conn, settings, tmp_path):
    root = project(tmp_path)
    before = (root / "league" / "rosters.csv").read_text()
    bad = page(); bad[3]["players"][0]["name"] = "Nobody"
    res = sync(conn, settings, root, fetch=lambda s: bad, catalog=catalog)
    assert res.status == "failed" and "T3: Nobody (yahoo y3)" in res.errors[0]
    assert (root / "league" / "rosters.csv").read_text() == before
    row = conn.execute("SELECT status, errors FROM raw.ingest_run ORDER BY id DESC LIMIT 1").fetchone()
    assert row[0] == "failed" and row[1][0]["table"] == "rosters"

def test_sync_fetch_error_is_recorded(conn, settings, tmp_path):
    def boom(s): raise RosterSyncError("需要人工登入")
    res = sync(conn, settings, project(tmp_path), fetch=boom, catalog=catalog)
    assert res.status == "failed" and res.errors == ["需要人工登入"]

def test_cli_requires_rosters_url(monkeypatch):
    monkeypatch.setattr("ingest.cli.load_settings", lambda: replace(load_settings(), yahoo_rosters_url=""))
    result = CliRunner().invoke(app, ["sync-rosters"])
    assert result.exit_code == 1 and "YAHOO_ROSTERS_URL" in result.output
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python -m pytest tests/test_ingest_yahoo_sync.py -v`
Expected: FAIL，`sync` 未定義

- [ ] **Step 3: 實作 `SyncResult`、`sync`、CLI `sync-rosters`**

`fetch_rosters`、`interactive_login` 在 Task 8 才實作；本 task 先在 `ingest/yahoo_rosters.py` 放兩個只 `raise NotImplementedError` 的同名函式讓 CLI 能 import，Task 8 補上。

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/test_ingest_yahoo_sync.py tests/test_ingest_yahoo_rosters.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add ingest/yahoo_rosters.py ingest/cli.py tests/test_ingest_yahoo_sync.py
git commit -m "feat: nba sync-rosters 指令：串起名單同步並記進 raw.ingest_run"
```

---

### Task 7: 每日排程與文件

**Files:**
- Modify: `scripts/daily_update.sh:16-37`
- Modify: `README.md`（指令表、每日排程段、§名單段）
- Modify: `docs/superpowers/specs/2026-10-03-waiver-trade-design.md` §3.1（加一行註記指到本案 spec）

- [ ] **Step 1: 改 `daily_update.sh`**

- `notify()` 的 `title` 改成 `"NBA 每日更新"`，訊息由呼叫端描述。
- 在 db 容器檢查通過的分支裡、`venv/bin/nba update` 之前加：

```bash
    echo "=== $(date '+%F %T') nba sync-rosters ==="
    venv/bin/nba sync-rosters
    sync_code=$?
    [ "$sync_code" -ne 0 ] && notify "名單同步失敗（結束碼 $sync_code），請看 logs/$(basename "$LOG")"
```

- script 結束碼仍只看 `nba update` 的 `code`；最後那則通知文字改成 `"nba update 結束碼 $code，請看 ..."`。

- [ ] **Step 2: 語法檢查**

Run: `bash -n scripts/daily_update.sh && echo ok`
Expected: `ok`

- [ ] **Step 3: 改文件**

- README 指令表加一列 `venv/bin/nba sync-rosters [--login]`：做什麼、`.env` 三個變數、`.yahoo-profile/` 是什麼、`--login` 只在 Yahoo 跳驗證碼時用、對不到的人加進 `league/yahoo_aliases.csv`（欄位說明）、結果記在 `raw.ingest_run`（`args.rosters.result` 三種值）。
- README 每日排程段：流程改成「sync-rosters → nba update」，名單同步失敗只通知不影響結束碼。
- README §名單段：「名單有異動時直接修改並 commit」改成「每日排程自動從 Yahoo 同步並 commit；要改名單去 Yahoo 改；未 commit 的手動修改會被覆蓋」。
- C spec §3.1 加一行：「2026-11-06 起由 `nba sync-rosters` 自動同步，見 `2026-11-06-yahoo-roster-sync-design.md`」。

- [ ] **Step 4: Commit**

```bash
git add scripts/daily_update.sh README.md docs/superpowers/specs/2026-10-03-waiver-trade-design.md
git commit -m "chore: 每日排程先同步 Yahoo 名單；更新 README 與 C spec 註記"
```

---

### Task 8: 瀏覽器抓取（Playwright）與解析 fixture

**前置：** `.env` 必須已填 `YAHOO_USERNAME`、`YAHOO_PASSWORD`、`YAHOO_ROSTERS_URL`。沒填就停下來告訴使用者，不要猜。

**Files:**
- Create: `ingest/yahoo_rosters.js`
- Modify: `ingest/yahoo_rosters.py`（取代 Task 6 的 `NotImplementedError` 版本）
- Create: `tests/fixtures/yahoo_startingrosters.html`
- Test: `tests/test_ingest_yahoo_parse.py`

**Interfaces:**
- Produces:
  - `ingest/yahoo_rosters.js`：spec 附錄 A 的 script，只保留 `teams` 的組裝並 `return teams`（刪掉 `flat`、`console.*`、`copy`、`window.__rosters`）。整個檔案是一個可被 `page.evaluate` 執行的 IIFE 字串。
  - `PARSE_SCRIPT = (Path(__file__).parent / "yahoo_rosters.js").read_text()`
  - `fetch_rosters(settings: Settings) -> list[dict]`：
    - `sync_playwright()` → `p.chromium.launch_persistent_context(str(PROFILE_DIR), channel="chrome", headless=HEADLESS)`；`context.set_default_timeout(30_000)`。
    - `page.goto(settings.yahoo_rosters_url, wait_until="domcontentloaded", timeout=60_000)`。
    - 若 `"login.yahoo.com" in page.url`：`_login(page, settings)` 後再 `goto` 名單頁一次。
    - 仍不在名單頁（URL 不含 `/startingrosters`）→ `RosterSyncError("需要人工登入：請執行 nba sync-rosters --login")`。
    - `page.wait_for_selector('table[id^="Tst-team-"]')` → `page.evaluate(PARSE_SCRIPT)` → 回傳。
    - 任何 `playwright` 的 `TimeoutError` 轉成 `RosterSyncError`（訊息含步驟名與 URL）。
  - `_login(page, settings)`：填 `input#login-username` → 按 `button#login-signin` → 填 `input#login-passwd` → 按 `button#login-signin`。選擇器以實際頁面為準，不對就改。
  - `interactive_login(settings)`：headed 開同一個 profile 到 `settings.yahoo_rosters_url`，印「請在視窗中登入」，`page.wait_for_url("**/startingrosters*", timeout=300_000)` 後關閉。
  - `HEADLESS = True`（模組常數；§6 若實測被擋改成 `False` 並在 README 說明）。

- [ ] **Step 1: 寫 `yahoo_rosters.js`、`fetch_rosters`、`_login`、`interactive_login`**

- [ ] **Step 2: 用真帳號跑一次並存 fixture**

Run: `venv/bin/nba sync-rosters`
Expected: stdout 第一行為 `committed` 或 `unchanged`；`git log -1 --format=%s` 若 committed 為 `chore: update rosters.csv (今天 時:分)`，且 `git show --name-only --format= HEAD` 只有 `league/rosters.csv`。

失敗時依訊息處理：對不到的人 → 檢查是否為別名問題，加進 `league/yahoo_aliases.csv` 後重跑（別名檔的修改另外 commit，不在自動 commit 裡）；登入被擋 → 先試 `HEADLESS = False`，再不行用 `--login`。

存 fixture：在 `fetch_rosters` 成功路徑暫時加 `Path("tests/fixtures/yahoo_startingrosters.html").write_text(page.content())` 跑一次，然後拿掉。

- [ ] **Step 3: Write the failing parse test**

```python
# tests/test_ingest_yahoo_parse.py
FIXTURE = Path(__file__).parent / "fixtures" / "yahoo_startingrosters.html"
pytestmark = pytest.mark.skipif(not FIXTURE.exists(), reason="沒有 Yahoo 頁面 fixture")

def test_parse_script_reads_twelve_teams():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        page.goto(FIXTURE.as_uri())
        teams = page.evaluate(PARSE_SCRIPT)
        browser.close()
    assert len(teams) == 12
    rows = to_rows(teams)
    assert all(r.slot in SLOTS for r in rows)
    assert all(r.yahoo_player_id and r.name != "(Empty)" for r in rows)
    assert 12 * 13 <= len(rows) <= 12 * 15
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/test_ingest_yahoo_parse.py -v`
Expected: PASS（fixture 存在時）

- [ ] **Step 5: 手動驗證三種登入情境並記下結果**

1. session 有效：`venv/bin/nba sync-rosters` → `unchanged`（剛跑過）。
2. session 失效：刪掉 `.yahoo-profile/` 後再跑 → 自動登入成功、`unchanged`。
3. `--login`：`venv/bin/nba sync-rosters --login` → 視窗開啟、登入後自動結束。

把三個結果（含 headless 或 headed）寫進最後的 PR／merge 說明。

- [ ] **Step 6: Commit**

```bash
git add ingest/yahoo_rosters.js ingest/yahoo_rosters.py tests/fixtures/yahoo_startingrosters.html tests/test_ingest_yahoo_parse.py
git commit -m "feat: Playwright 抓取 Yahoo Starting Rosters（持久 profile、自動登入、--login 救援）"
```

---

### Task 9: 整合驗證

- [ ] **Step 1: 全部測試**

Run: `venv/bin/python -m pytest -q`
Expected: 全綠

- [ ] **Step 2: 用排程 script 跑一次**

Run: `scripts/daily_update.sh; echo "exit $?"`
Expected: `logs/nba-update-<今天>.log` 有 `nba sync-rosters` 與 `nba update` 兩段；sync 那段第一行為 `unchanged` 或 `committed`；沒有通知跳出。

- [ ] **Step 3: 確認 git 狀態**

Run: `git status --porcelain`
Expected: 只有與本案無關的既有未追蹤檔（`.DS_Store`、`docs/presentations/`）；`.yahoo-profile/` 不出現。
