# 交易建議改為「雙贏」與「接近等值」（分析端）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 交易搜尋改為雙方對稱的名單平衡，每筆交易多算「對方 ΔE」；拿掉不限佔優程度的主表，改成「雙贏」表（我方 ΔE > 0 且對方 ΔE ≥ 0）與原本的「接近等值」表，兩張表都帶對方 ΔE，寫入資料庫（migration `0009`）與報告。

**Architecture:** `analysis/moves.py` 的 `_trade_pool` 改成以整數索引陣列向量化列舉候選交易（每筆 8 個位置：給出 2、收到 2、我方補／丟、對方補／丟），2 換 1 先批次算對方 T 的 E 選 T 的丟人，1 換 2 先批次算我方 E 選我方的丟人，再對留下的候選一次算我方 ΔE、對方 ΔE 與金額差；`_best_free_agent` 改成可替任一隊挑補人。`_trade_pool` 回傳不去重的候選（只留我方 ΔE > 0），`win_win_trades`、`near_even_trades` 各自先套用自己的條件、再對每個「對象 × 收到」留我方 ΔE 最大者（先篩選、再去重，spec §3.1），最後取前 30。migration `0009` 放寬 `projection.moves_trade.kind` 的 CHECK（保留 `main` 給歷史紀錄）並新增 `opp_delta`；`write_moves` 寫 `win_win` 與 `opp_delta`，報告改成兩節並多一欄「對方 ΔE」。

**Tech Stack:** Python 3.12、pandas、numpy、scipy（既有依賴）、Alembic、psycopg 3、pytest（PostgreSQL `nba_test`）。

**Spec:** `docs/superpowers/specs/2026-10-04-win-win-trades-design.md`（本計畫實作 §3 與 §6 的分析端列：對方 ΔE、雙贏表、接近等值、migration）。背景：`docs/superpowers/specs/2026-10-03-waiver-trade-design.md`（C）§4、§5.2、§5.3。API（§4）與網頁（§5）在 `nba-fantasy-web`，不在本計畫。

## Global Constraints

- 從 `main` 開 branch `feat/win-win-trades` 實作；不要碰既有的 `feat/daily-cron` branch。
- 一律用 `venv/bin/pytest`、`venv/bin/python`；不新增任何依賴套件（`pyproject.toml` 不動）。
- 測試共用 `nba_test` 資料庫：**同一時間只能有一個 pytest 在跑**。
- 不讀取、不印出 `.env` 的內容。
- 實作者不執行 `nba`／`nba-analysis` 指令、不碰開發用資料庫；實際資料的計時檢查見文末「交付後」（controller 執行）。
- `analysis` 不 import `ingest`。
- 對方 ΔE（spec §3.1，逐字）：對方 T 的 E：T 的陣容對其他 11 隊的每週預期勝類數。算法跟我方的 E 相同（C §4），我方陣容要換成交易後的陣容。對方 ΔE ＝ T 交易後的 E − T 交易前的 E。
- 名單平衡（spec §3.1，逐字）：收到的人比給出的人多：丟掉「丟了 ΔE 損失最小」的非 IL 球員。給出的人比收到的人多：補上「單獨加入時 ΔE 最大」的自由球員。我方本來就照這個規則；對方依自己的 E 做同樣的選擇。補人時，雙方不能選同一位自由球員，我方先選。我方 ΔE 改用 T 平衡後的陣容來計算。
- 先篩選、再去重（spec §3.1，使用者 2026-10-04 決定）：每張表先套用自己的條件，再在符合條件的排列中，每個「對象 × 收到組合」只保留我方 ΔE 最大的一筆，然後依我方 ΔE 取前 30。
- 兩張表（spec §3.2）：雙贏（`win_win`）＝ 我方 ΔE > 0 且對方 ΔE ≥ 0；接近等值（`near_even`）＝ 我方 ΔE > 0 且金額差（收到 − 給出）≤ +$5；兩張都依我方 ΔE 由大到小取前 30；同一筆可同時出現在兩張表。常數沿用 `TRADE_TOP = 30`、`NEAR_EVEN_MAX = 5.0`。
- 資料表（spec §3.3）：`projection.moves_trade.kind` 允許 `main`、`win_win`、`near_even`；既有 `main` 列不動，新的執行只寫 `win_win`、`near_even`。新增 `opp_delta double precision`、可為 NULL，舊資料為 NULL。
- 報告（spec §3.4）：交易段落兩節，標題逐字為「雙贏交易」與「接近等值的交易（金額差 ≤ +$5）」，兩節都在「ΔE」後多一欄「對方 ΔE」，格式同 ΔE（`+0.123`）。
- 效能（spec §3.5）：12 隊各算一次的總時間 ≤ 60 秒（原本約 17 秒）。
- 技術選擇（不改需求）：
  - 對方丟人的候選是 T 原本的非 IL 球員扣掉這筆交易換出去的人（與我方 1 換 2 的丟人候選「我隊原本的非 IL 球員扣掉給出的人」對稱）；剛收到的人不在丟人候選內。
  - 對方的最佳自由球員與我方相同，以「交易前的陣容單獨加入該球員、不丟人」時該隊的 E 判斷，每個 T 算一次（`_best_free_agent(state, team)`）。
  - 三種交易組合中，同一筆交易最多只有一方需要補人（2 換 1 是我方補、T 丟；1 換 2 是我方丟、T 補），所以「雙方不能選同一位自由球員」在同一筆交易內自動成立，不另寫排除邏輯（見「待使用者確認」第 1 點）。
  - 丟人選擇同分時取列舉順序在前者（與現行 `drop_duplicates` 保留第一筆的行為相同）。
  - spec §3.1 的「排列」指同一組收到球員的不同給法：每種（給出, 收到）的補人與丟人由名單平衡規則先決定（我方丟人依我方 E、T 丟人依 T 的 E），每種給法在 pool 裡只有一筆；篩選與去重是在這些給法之間進行，不會為了符合條件改選較差的丟人。
  - `_trade_pool` 先濾掉我方 ΔE ≤ 0（兩張表都要求 > 0），依我方 ΔE 穩定排序後回傳；去重在 `_top_trades` 裡做（`drop_duplicates(["team", "get"])` 保留第一筆＝我方 ΔE 最大者）。金額差在 `_trade_pool` 內以陣列向量化計算（pool 不去重後列數多，逐列 `reindex` 會太慢）。
  - 對方補／丟的球員只用來算 ΔE，不寫入資料庫、不出現在報告（spec §3.3、§3.4 只要求對方 ΔE；見「待使用者確認」第 2 點）。
  - 雙贏表空的時候，報告該節顯示「（沒有雙贏的交易）」；接近等值表空的時候沿用「（沒有能提升的交易）」。
  - migration `0009` 降版時先刪掉 `kind = 'win_win'` 的列，再把 CHECK 改回 `('main', 'near_even')`（`opp_delta` 欄一併刪除）。
  - `0005` 的欄位 CHECK 由 PostgreSQL 自動命名為 `moves_trade_kind_check`，`0009` 以這個名稱刪除後重建（同名）。
- 不留死碼；沒有用到的 import 一併移除（`itertools.product` 在 Task 2 之後不再使用）。docstring／註解用繁體中文，與既有檔案風格一致。
- 改 code 的同一個 commit 同步更新會因此失真的文件（README、spec）。
- 每個 commit 結尾加 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`；若實作者所在環境指定了不同的 Co-Authored-By 行，改用環境指定的那一行。

## Review Focus

1. 名單裡有沒有預測的球員（`moves_missing` 的那些人）：他們在 `state.teams` 裡、但不在 `state.x`；週量視為 0、仍佔一個名額，可以被交易、對方 ΔE 照算，不得 `KeyError`（Task 2 `test_unprojected_roster_player_counts_as_zero`）。
2. 沒有任何自由球員：2 換 1 我方不補人、1 換 2 對方不補人（少一人），兩邊 ΔE 照算、不出現 NaN（Task 2 `test_one_for_two_without_free_agents_opponent_stays_short`；既有 `test_two_for_one_without_free_agents`）。
3. 對方只有 1 名或 0 名非 IL 球員（全隊 IL）：無法 2 換 1 丟人、無法 1 換 2，只列 1 換 1 或整隊略過，不得因空陣列 reshape／argmax 崩潰（Task 2 `test_opponent_with_empty_roster_is_skipped`、改寫後的 `test_trades_keep_best_row_per_team_and_get`）。
4. 對方 ΔE 剛好等於 0：算雙贏（≥ 0）；略小於 0 不算；雙贏表與接近等值表各自排序、各取前 30（Task 3 `test_win_win_keeps_non_negative_opponent_delta_in_order`）。
5. `0009` 之前的舊執行（只有 `main`、沒有 `opp_delta`）：升版後原列保留、`opp_delta` 為 NULL；新執行不再寫 `main`，每筆都有 `opp_delta`（Task 1 `test_0009_keeps_main_rows_and_allows_win_win`；Task 3 改寫後的 `test_run_writes_a_set_per_team`）。

## 檔案結構

| 檔案 | 責任 |
|---|---|
| `migrations/versions/0009_moves_win_win.py`（新） | `moves_trade.kind` 允許 `win_win`（保留 `main`）；新增 `opp_delta` |
| `analysis/moves.py`（改） | Task 2：`_best_free_agent(state, team)`、`_block`／`_pairs`／`_others`／`_best`、`_trade_pool` 雙方平衡與 `opp_delta`；Task 3：`win_win_trades`、`near_even_trades`、`_top_trades`、`trades`、`Moves.win_win`、`compute`、`write_moves`、`render_report` |
| `tests/test_migrations.py`（改） | `0009` 升降版 |
| `tests/test_analysis_moves_search.py`（改） | 對方 ΔE、雙方平衡、兩張表的篩選 |
| `tests/test_analysis_moves_report.py`（改） | 報告兩節、`compute` 從同一份 pool 切兩張表 |
| `tests/test_analysis_moves_store.py`、`tests/test_analysis_moves_run.py`（改） | `win_win` 與 `opp_delta` 寫入 |
| `README.md`、`docs/superpowers/specs/2026-10-03-waiver-trade-design.md`、`docs/superpowers/specs/2026-10-04-win-win-trades-design.md`（改） | 說明與狀態 |

`ingest/cli.py` 的 `_update_moves` 只呼叫 `moves.run`，不用改；`analysis/cli.py` 的 `moves` 指令只印 E 與報告路徑，不用改。

---

### Task 1: migration `0009`

**Files:**
- Create: `migrations/versions/0009_moves_win_win.py`
- Test: `tests/test_migrations.py`

**Interfaces:**
- Consumes: `0005` 建立的 `projection.moves_trade`（欄位 CHECK `moves_trade_kind_check`：`kind IN ('main', 'near_even')`）；`0008` 為目前 head。
- Produces（Task 3 與 `nba-fantasy-web` 的 API 依賴）：
  - `projection.moves_trade.kind` 的 CHECK 為 `kind IN ('main', 'win_win', 'near_even')`，名稱仍為 `moves_trade_kind_check`。
  - 新欄位 `projection.moves_trade.opp_delta double precision`（可為 NULL，放在最後一欄）。
  - 主鍵 `(run_id, kind, rank)` 與其他欄位不變。

- [ ] **Step 1: 寫失敗的測試**

在 `tests/test_migrations.py` 檔尾加上：

```python
def test_moves_trade_opp_delta_column(conn):
    assert conn.execute(
        "SELECT data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = 'projection' AND table_name = 'moves_trade' AND column_name = 'opp_delta'"
    ).fetchall() == [("double precision", "YES")]


def test_0009_keeps_main_rows_and_allows_win_win(conn, settings, test_db):
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", settings.sqlalchemy_url(test_db))
    truncate_projection(conn)
    trade = ("INSERT INTO projection.moves_trade (run_id, kind, rank, team, give_ids, get_ids, delta, dollar_diff) "
             "VALUES (%s, %s, 1, 'B', ARRAY['a1'], ARRAY['b1'], 0.3, 7.5)")
    command.downgrade(cfg, "0008")
    try:
        assert conn.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema = 'projection' "
                            "AND table_name = 'moves_trade' AND column_name = 'opp_delta'").fetchone() == (0,)
        run_id = conn.execute(
            "INSERT INTO projection.moves_run (season, source, team, my_team, variance_scale, expected_wins, "
            "category_rates, rosters_dirty) VALUES (2027, 's', 'A', 'A', 2.0, 6.0, '{}', false) RETURNING id"
        ).fetchone()[0]
        conn.execute(trade, (run_id, "main"))
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(trade, (run_id, "win_win"))
    finally:
        command.upgrade(cfg, "head")
    # 0009 之前的執行：main 列保留，opp_delta 為 NULL
    assert conn.execute("SELECT kind, delta, opp_delta FROM projection.moves_trade").fetchall() == [("main", 0.3, None)]
    conn.execute(trade, (run_id, "win_win"))
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(trade, (run_id, "other"))
    # 降版刪掉 win_win 列，main 列保留
    command.downgrade(cfg, "0008")
    try:
        assert conn.execute("SELECT kind FROM projection.moves_trade").fetchall() == [("main",)]
    finally:
        command.upgrade(cfg, "head")
```

（檔頭已 import `psycopg`、`pytest`、`command`、`Config`、`ALEMBIC_INI`、`truncate_projection`，不用再加。）

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_migrations.py -k "opp_delta or 0009" -v`
Expected: FAIL — `test_moves_trade_opp_delta_column` 回傳 `[]`；`test_0009_...` 在升版後插入 `win_win` 時 `CheckViolation`。

- [ ] **Step 3: 寫 migration**

建立 `migrations/versions/0009_moves_win_win.py`：

```python
"""moves trade: win-win kind and opponent delta

Revision ID: 0009
Revises: 0008
Create Date: 2026-10-04
"""
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0005 的欄位 CHECK 由 PostgreSQL 自動命名為 moves_trade_kind_check；main 保留給 0009 之前的歷史紀錄
    op.execute("ALTER TABLE projection.moves_trade DROP CONSTRAINT moves_trade_kind_check")
    op.execute("ALTER TABLE projection.moves_trade ADD CONSTRAINT moves_trade_kind_check "
               "CHECK (kind IN ('main', 'win_win', 'near_even'))")
    op.execute("ALTER TABLE projection.moves_trade ADD COLUMN opp_delta double precision")


def downgrade() -> None:
    # 0008 的 CHECK 不允許 win_win：先刪掉這些列
    op.execute("DELETE FROM projection.moves_trade WHERE kind = 'win_win'")
    op.execute("ALTER TABLE projection.moves_trade DROP COLUMN opp_delta")
    op.execute("ALTER TABLE projection.moves_trade DROP CONSTRAINT moves_trade_kind_check")
    op.execute("ALTER TABLE projection.moves_trade ADD CONSTRAINT moves_trade_kind_check "
               "CHECK (kind IN ('main', 'near_even'))")
```

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_migrations.py tests/test_analysis_moves_store.py -v`
Expected: PASS（`test_0008_...` 從 head 降到 `0007` 會經過 `0009` 的降版，也要通過；`test_trade_kind_is_checked_and_children_cascade` 的 `'other'` 仍被拒絕）。

- [ ] **Step 5: Commit**

```bash
git add migrations/versions/0009_moves_win_win.py tests/test_migrations.py
git commit -m "feat(db): allow win_win trade kind and add opp_delta

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: 對方 ΔE 與雙方對稱的名單平衡

**Files:**
- Modify: `analysis/moves.py`（第 7 行 import；第 152–220 行：`TRADE_TOP` 到 `_trade_pool` 結尾）
- Modify: `docs/superpowers/specs/2026-10-03-waiver-trade-design.md`（§5.2 的 T 隊名單平衡）
- Test: `tests/test_analysis_moves_search.py`

**Interfaces:**
- Consumes: `analysis.matchup.team_amounts`、`win_probs`、`expected_wins`（不變）；`moves._opponents(state) -> (names, mu (11, C), n (11,))`、`moves._evaluate(state, mu_me, n_me, opp_mu, opp_n, team_idx=None, team_mu=None, team_n=None) -> (E (k,), 各類平均勝率 (k, C))`、`moves.current(state)`、`moves._labels`（都不變）。
- Produces（Task 3 依賴）：
  - `moves.TRADE_COLUMNS = ["team", "give", "get", "fill", "drop", "delta", "opp_delta", "gain_cat", "loss_cat", "dollar_diff"]`。
  - `moves._trade_pool(state: LeagueState) -> pd.DataFrame`：欄位為 `TRADE_COLUMNS`；只含 `delta > 0`、依 `delta` 由大到小（穩定排序）；**不去重**：每個（team, give, get）一筆，同一個（team, get）可以有多筆；`opp_delta`、`dollar_diff` 為 float；`give`／`get` 為 tuple；`fill`／`drop` 為球員 id 或缺值。
  - `moves._best_free_agent(state: LeagueState, team: str) -> str | None`（原本的 `(state, opp_mu, opp_n)` 簽名移除）。
  - `moves._top_trades(pool, top, max_dollar_gain)` 簽名不變，但改成「先依 `max_dollar_gain` 篩選、再每個（team, get）留第一筆、再取前 top」（Task 3 會再改簽名）；`trades(state, top, max_dollar_gain)` 因此仍回傳去重後的交易。
  - 本 task 不動 `Moves`、`compute`、`write_moves`、`render_report`（`write_moves` 以屬性取值，多出的 `opp_delta` 欄不影響）。

- [ ] **Step 1: 寫失敗的測試**

在 `tests/test_analysis_moves_search.py`：

1. 檔頭 import 改成：

```python
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from analysis import moves
from analysis.categories import CATEGORIES
from analysis.league import League
from analysis.projection import PROJECTION_COLUMNS
```

2. 在 `flat` 函式之後加上三個 helper：

```python
def only(**kw) -> list[float]:
    """只有指定類別有值、其餘為 0 的每類週量。"""
    v = flat(0)
    for cat, amount in kw.items():
        v[CATEGORIES.index(cat)] = amount
    return v


def e_of(s: moves.LeagueState, teams: dict[str, list[str]], me: str) -> float:
    """手算：以 teams 為聯盟名單時 me 的 E。"""
    return moves.current(replace(s, teams=teams, me=me))[0]


def row(s: moves.LeagueState, give: tuple, get: tuple) -> pd.Series:
    out = moves.trades(s, top=10**6)
    hit = out[(out["give"] == give) & (out["get"] == get)]
    assert len(hit) == 1, out[["give", "get", "delta", "opp_delta"]]
    return hit.iloc[0]
```

3. 把既有的 `test_trades_keep_best_row_per_team_and_get` 整段換成（原本的 B 有兩人，2 換 1 現在會讓 B 丟人而變成我方最佳，測試意圖是去重，所以讓 B 只有一人、只剩 1 換 1）：

```python
def test_trades_keep_best_row_per_team_and_get():
    # B 只有一人：只有 1 換 1。a1、a2、a3 任一個換 b1 都讓我隊變好；只留 ΔE 最大者（給出最弱的 a1）
    s = state({"a1": flat(0), "a2": flat(1), "a3": flat(1), "b1": flat(4)},
              {"A": ["a1", "a2", "a3"], "B": ["b1"]}, [])
    out = moves.trades(s, top=1000)
    assert not out.duplicated(["team", "get"]).any()
    row = out[out["get"] == ("b1",)]
    assert len(row) == 1 and row.iloc[0]["give"] == ("a1",)
```

4. 在檔尾（`test_labels_show_dash_when_no_category_improved_or_worsened` 之後）加上：

```python
def test_one_for_one_opp_delta_by_hand():
    s = state({"a1": only(pts=1, reb=-1), "a2": flat(1), "b1": only(reb=2, pts=-1), "c1": flat(0)},
              {"A": ["a1", "a2"], "B": ["b1"], "C": ["c1"]}, [])
    r = row(s, ("a1",), ("b1",))
    after = {"A": ["b1", "a2"], "B": ["a1"], "C": ["c1"]}
    assert r["delta"] == pytest.approx(e_of(s, after, "A") - e_of(s, s.teams, "A"))
    assert r["opp_delta"] == pytest.approx(e_of(s, after, "B") - e_of(s, s.teams, "B"))


def test_two_for_one_opponent_drops_least_costly_and_our_delta_uses_it():
    s = state({"a1": flat(-1), "a2": flat(-1), "b1": flat(4), "b2": flat(1), "b3": flat(-3), "c1": flat(1), "f": flat(1)},
              {"A": ["a1", "a2"], "B": ["b1", "b2", "b3"], "C": ["c1"]}, ["f"])
    r = row(s, ("a1", "a2"), ("b1",))
    assert r["fill"] == "f" and r["drop"] is None
    after = {"A": ["b1", "f"], "B": ["b2", "a1", "a2"], "C": ["c1"]}  # 對方丟掉拖累最多的 b3
    assert r["delta"] == pytest.approx(e_of(s, after, "A") - e_of(s, s.teams, "A"))
    assert r["opp_delta"] == pytest.approx(e_of(s, after, "B") - e_of(s, s.teams, "B"))


def test_each_side_picks_free_agent_by_own_expected_wins():
    s = state({"a1": only(reb=-1), "b1": only(ast=-1), "c1": flat(0), "f_reb": only(reb=1), "f_ast": only(ast=1)},
              {"A": ["a1"], "B": ["b1"], "C": ["c1"]}, ["f_reb", "f_ast"])
    assert moves._best_free_agent(s, "A") == "f_reb" and moves._best_free_agent(s, "B") == "f_ast"


def test_one_for_two_opponent_fills_with_own_best_free_agent():
    s = state({"a1": flat(0), "a2": flat(0), "a3": only(reb=-1), "b1": only(pts=1), "b2": only(stl=1), "b3": only(ast=-1),
               "c1": flat(0), "f_reb": only(reb=1), "f_ast": only(ast=1)},
              {"A": ["a1", "a2", "a3"], "B": ["b1", "b2", "b3"], "C": ["c1"]}, ["f_reb", "f_ast"])
    assert moves._best_free_agent(s, "A") == "f_reb" and moves._best_free_agent(s, "B") == "f_ast"
    r = row(s, ("a3",), ("b1", "b2"))
    assert r["fill"] is None and r["drop"] in {"a1", "a2"}
    after = {"A": [p for p in ("a1", "a2") if p != r["drop"]] + ["b1", "b2"], "B": ["b3", "a3", "f_ast"], "C": ["c1"]}
    assert r["delta"] == pytest.approx(e_of(s, after, "A") - e_of(s, s.teams, "A"))
    assert r["opp_delta"] == pytest.approx(e_of(s, after, "B") - e_of(s, s.teams, "B"))


def test_only_one_side_adds_a_free_agent_per_trade():
    # 雙方的最佳自由球員都是 f：2 換 1 只有我方補 f（對方丟人）；1 換 2 只有對方補 f（我方丟人）
    s = state({"a1": flat(0), "a2": flat(0), "a3": flat(-2), "b1": flat(2), "b2": flat(2), "b3": flat(-3), "c1": flat(0),
               "f": flat(1), "g": flat(0.5)},
              {"A": ["a1", "a2", "a3"], "B": ["b1", "b2", "b3"], "C": ["c1"]}, ["f", "g"])
    assert moves._best_free_agent(s, "A") == moves._best_free_agent(s, "B") == "f"
    out = moves.trades(s, top=10**6)
    two = out[out["give"].map(len) == 2]
    assert not two.empty and set(two["fill"]) == {"f"} and two["drop"].map(lambda d: d is None).all()
    r = row(s, ("a3",), ("b1", "b2"))
    assert r["fill"] is None
    after = {"A": [p for p in ("a1", "a2") if p != r["drop"]] + ["b1", "b2"], "B": ["b3", "a3", "f"], "C": ["c1"]}
    assert r["opp_delta"] == pytest.approx(e_of(s, after, "B") - e_of(s, s.teams, "B"))


def test_one_for_two_without_free_agents_opponent_stays_short():
    s = state({"a1": flat(0), "a2": flat(0), "a3": flat(-2), "b1": flat(2), "b2": flat(2), "b3": flat(0), "c1": flat(0)},
              {"A": ["a1", "a2", "a3"], "B": ["b1", "b2", "b3"], "C": ["c1"]}, [])
    r = row(s, ("a3",), ("b1", "b2"))
    after = {"A": [p for p in ("a1", "a2") if p != r["drop"]] + ["b1", "b2"], "B": ["b3", "a3"], "C": ["c1"]}
    assert r["delta"] == pytest.approx(e_of(s, after, "A") - e_of(s, s.teams, "A"))
    assert r["opp_delta"] == pytest.approx(e_of(s, after, "B") - e_of(s, s.teams, "B"))


def test_unprojected_roster_player_counts_as_zero():
    # ghost 在名單上但沒有預測：週量視為 0、仍佔一個名額（與 team_amounts、len(roster) 一致）
    s = state({"a1": flat(-1), "b1": flat(2), "c1": flat(0)}, {"A": ["a1"], "B": ["b1", "ghost"], "C": ["c1"]}, [])
    r = row(s, ("a1",), ("ghost",))
    after = {"A": ["ghost"], "B": ["b1", "a1"], "C": ["c1"]}
    assert r["delta"] == pytest.approx(e_of(s, after, "A") - e_of(s, s.teams, "A"))
    assert r["opp_delta"] == pytest.approx(e_of(s, after, "B") - e_of(s, s.teams, "B"))


def test_opponent_with_empty_roster_is_skipped():
    s = state({"a1": flat(-1), "a2": flat(0), "c1": flat(1), "c2": flat(0)},
              {"A": ["a1", "a2"], "B": [], "C": ["c1", "c2"]}, [])
    out = moves.trades(s, top=1000)
    assert not out.empty and set(out["team"]) == {"C"}


def test_pool_is_not_deduplicated_and_has_opp_delta_of_both_signs():
    rng = np.random.default_rng(2)
    teams = {t: [f"{t}{i}" for i in range(5)] for t in "ABCD"}
    ids = [p for v in teams.values() for p in v] + ["f1", "f2"]
    x = pd.DataFrame(rng.normal(0, 3, (len(ids), C)), index=ids, columns=list(CATEGORIES))
    s = moves.LeagueState(x=x, dollars=pd.Series(rng.uniform(0, 30, len(ids)), index=ids), teams=teams, me="A",
                          free_agents=["f1", "f2"], tau2=np.ones(C) * 20, variance_scale=2.0, source="t", missing=[])
    pool = moves._trade_pool(s)
    assert list(pool.columns) == moves.TRADE_COLUMNS
    assert (pool["delta"] > 0).all() and pool["delta"].is_monotonic_decreasing
    assert np.isfinite(pool["opp_delta"].astype(float)).all()
    assert (pool["opp_delta"] >= 0).any() and (pool["opp_delta"] < 0).any()
    # 不去重：每個（對象, 給出, 收到）一筆，同一個（對象, 收到）可有多種給法
    assert not pool.duplicated(["team", "give", "get"]).any() and pool.duplicated(["team", "get"]).any()
    for r in pool.itertuples(index=False):
        assert r.dollar_diff == pytest.approx(s.dollars[list(r.get)].sum() - s.dollars[list(r.give)].sum())
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_moves_search.py -v`
Expected: FAIL — 新測試在讀 `opp_delta` 時 `KeyError`，`test_each_side_picks_free_agent_by_own_expected_wins` 等呼叫 `_best_free_agent(s, "A")` 時 `TypeError`（舊簽名）；`test_trades_keep_best_row_per_team_and_get` 與既有其他測試仍通過。

- [ ] **Step 3: 實作**

`analysis/moves.py` 第 7 行改成：

```python
from itertools import combinations
```

把第 152 行 `TRADE_TOP = 30` 起、到 `_trade_pool` 結尾（第 220 行 `return out[TRADE_COLUMNS]`）整段換成下面的程式碼（舊的 `_best_free_agent(state, opp_mu, opp_n)` 與 `_candidates` 整段刪除；`_top_trades` 見 Step 4）：

```python
TRADE_TOP = 30
NEAR_EVEN_MAX = 5.0
TRADE_COLUMNS = ["team", "give", "get", "fill", "drop", "delta", "opp_delta", "gain_cat", "loss_cat", "dollar_diff"]
# 候選交易的 8 個位置（值為球員在 x 的列號；空位指向最後一列的 0 向量）：給出 2、收到 2、我方補／丟、對方補／丟
SLOTS = ("give1", "give2", "get1", "get2", "fill", "drop", "opp_fill", "opp_drop")
ME_IN, ME_OUT = [2, 3, 4], [0, 1, 5]
OPP_IN, OPP_OUT = [0, 1, 6], [2, 3, 7]


def _best_free_agent(state: LeagueState, team: str) -> str | None:
    """單獨加入 team（不丟人）時該隊 E 最大的自由球員：我方 2 換 1 的補人（C spec §5.2）；
    對方 1 換 2 的補人依對方自己的 E 用同一規則（win-win spec §3.1）。"""
    fa = [f for f in state.free_agents if f in state.x.index]
    if not fa:
        return None
    view = replace(state, me=team)
    _, opp_mu, opp_n = _opponents(view)
    ids = state.teams[team]
    mu = team_amounts(state.x, ids) + state.x.loc[fa].to_numpy(dtype=float)
    e, _ = _evaluate(view, mu, np.full(len(fa), len(ids) + 1.0), opp_mu, opp_n)
    return fa[int(e.argmax())]


def _block(none: int, shape: tuple[int, ...], **slots) -> np.ndarray:
    """一批候選交易 (∏shape, 8)：slots 依 SLOTS 命名、可 broadcast 到 shape；沒給的位置為空位 none。"""
    out = np.full(shape + (len(SLOTS),), none, dtype=int)
    for name, v in slots.items():
        out[..., SLOTS.index(name)] = v
    return out.reshape(-1, len(SLOTS))


def _pairs(n: int) -> np.ndarray:
    """0..n−1 的所有兩兩組合 (n(n−1)/2, 2)。"""
    return np.array(list(combinations(range(n), 2)), dtype=int).reshape(-1, 2)


def _others(n: int) -> np.ndarray:
    """(n, n−1)：第 j 列為 0..n−1 去掉 j（丟人不能丟同一筆交易換出去的人）。"""
    return np.array([[k for k in range(n) if k != j] for j in range(n)], dtype=int).reshape(n, max(n - 1, 0))


def _best(c: np.ndarray, choices: int, score) -> np.ndarray:
    """c 每連續 choices 列是同一筆交易的不同丟人選擇；每組只留 score(c) 最大的一列（同分取先列者）。"""
    if not len(c):
        return c
    best = score(c).reshape(-1, choices).argmax(axis=1)
    return c.reshape(-1, choices, len(SLOTS))[np.arange(len(best)), best]


def _trade_pool(state: LeagueState) -> pd.DataFrame:
    """對每個對手 T 列舉 1 換 1、2 換 1、1 換 2（C spec §5.2），雙方都做名單平衡（win-win spec §3.1）：
    2 換 1 我方補我方的最佳自由球員、T 丟掉讓 T 的 E 最大的一人；1 換 2 我方丟掉讓我方 E 最大的一人、T 補 T 的最佳自由球員。
    每筆算我方 ΔE（T 換成平衡後的陣容）、對方 ΔE（T 對 11 隊的 E，我隊換成交易後的陣容）與金額差（收到 − 給出）。
    只留我方 ΔE > 0，依我方 ΔE 由大到小（穩定排序）；不去重、不截斷：兩張表各自先篩選再去重（win-win spec §3.1）。"""
    names, opp_mu, opp_n = _opponents(state)
    mine = state.teams[state.me]
    base_e, base_cats = current(state)
    ids = list(dict.fromkeys([*state.x.index, *(p for team in state.teams.values() for p in team)]))
    pos, none = {p: i for i, p in enumerate(ids)}, len(ids)
    x = np.vstack([state.x.reindex(ids).fillna(0.0).to_numpy(dtype=float), np.zeros((1, len(CATEGORIES)))])
    label = np.array([*ids, None], dtype=object)
    dollars = np.append(state.dollars.reindex(ids).fillna(0.0).to_numpy(dtype=float), 0.0)
    mu_me, n_me = team_amounts(state.x, mine), float(len(mine))
    fill = _best_free_agent(state, state.me)
    m = np.array([pos[p] for p in mine], dtype=int)

    def move(c, mu, n, add, remove):
        return (mu + x[c[:, add]].sum(axis=1) - x[c[:, remove]].sum(axis=1),
                n + (c[:, add] != none).sum(axis=1) - (c[:, remove] != none).sum(axis=1))

    def players(rows) -> list[tuple]:
        return [tuple(p for p in r if p is not None) for r in label[rows]]

    frames = []
    for t, team in enumerate(names):
        theirs = state.teams[team]
        if not mine or not theirs:
            continue
        view_names, view_mu, view_n = _opponents(replace(state, me=team))
        me_at = view_names.index(state.me)
        opp_base = _evaluate(state, opp_mu[t][None, :], opp_n[t:t + 1], view_mu, view_n)[0][0]
        opp_fill = _best_free_agent(state, team)

        def ours(c):
            me_mu, me_n = move(c, mu_me, n_me, ME_IN, ME_OUT)
            t_mu, t_n = move(c, opp_mu[t], opp_n[t], OPP_IN, OPP_OUT)
            return _evaluate(state, me_mu, me_n, opp_mu, opp_n, t, t_mu, t_n)

        def theirs_e(c):
            me_mu, me_n = move(c, mu_me, n_me, ME_IN, ME_OUT)
            t_mu, t_n = move(c, opp_mu[t], opp_n[t], OPP_IN, OPP_OUT)
            return _evaluate(state, t_mu, t_n, view_mu, view_n, me_at, me_mu, me_n)[0]

        h = np.array([pos[p] for p in theirs], dtype=int)
        a, b = len(m), len(h)
        pm, ph = _pairs(a), _pairs(b)
        one = _block(none, (a, b), give1=m[:, None], get1=h[None, :])
        two = _block(none, (len(pm), b, b - 1), give1=m[pm[:, 0], None, None], give2=m[pm[:, 1], None, None],
                     get1=h[None, :, None], fill=pos[fill] if fill else none, opp_drop=h[_others(b)][None, :, :])
        three = _block(none, (a, len(ph), a - 1), give1=m[:, None, None], get1=h[ph[:, 0]][None, :, None],
                       get2=h[ph[:, 1]][None, :, None], drop=m[_others(a)][:, None, :],
                       opp_fill=pos[opp_fill] if opp_fill else none)
        c = np.vstack([one, _best(two, b - 1, theirs_e), _best(three, a - 1, lambda c: ours(c)[0])])
        e, cats = ours(c)
        gain, loss = _labels(cats, base_cats)
        frames.append(pd.DataFrame({"team": team, "give": players(c[:, :2]), "get": players(c[:, 2:4]),
                                    "fill": label[c[:, 4]], "drop": label[c[:, 5]], "delta": e - base_e,
                                    "opp_delta": theirs_e(c) - opp_base, "gain_cat": gain, "loss_cat": loss,
                                    "dollar_diff": dollars[c[:, 2:4]].sum(axis=1) - dollars[c[:, :2]].sum(axis=1)}))
    if not frames:
        return pd.DataFrame(columns=TRADE_COLUMNS)
    out = pd.concat(frames, ignore_index=True)
    return out[out["delta"] > 0].sort_values("delta", ascending=False, kind="mergesort")[TRADE_COLUMNS]
```

說明（給 reviewer）：

- `x` 的列包含 `state.x` 的所有球員，加上名單上沒有預測的球員（0 向量），最後再加一列 0 向量當空位；人數變化以「不是空位的格子數」計算，與 `team_amounts`／`len(roster)` 一致。
- 2 換 1 的 `two` 形狀為 (我隊兩兩組合, 收到, T 的丟人)，最後一軸是 T 的丟人選擇，`_best` 以 T 的 E 選；1 換 2 的 `three` 形狀為 (給出, T 的兩兩組合, 我方丟人)，最後一軸以我方 E 選。之後對留下的候選一次算我方 E、各類勝率與 T 的 E。
- 我方 E：11 個對手中第 `t` 個換成 T 平衡後的陣容。T 的 E：T 的 11 個對手中我隊（第 `me_at` 個）換成我隊交易後的陣容。
- `opp_base` 是 T 交易前對 11 隊的 E。
- `dollars` 與 `x` 同列序（空位為 0），金額差 ＝ 收到兩格的金額和 − 給出兩格的金額和；補入、丟掉的球員不計（與現行定義相同）。
- 每個（給出, 收到）在 `c` 裡只有一列，所以回傳的 pool 不去重也不會有完全重複的交易。

- [ ] **Step 4: `_top_trades` 改成先篩選再去重**

`_top_trades` 整段換成（簽名不變；Task 3 會再改）：

```python
def _top_trades(pool: pd.DataFrame, top: int, max_dollar_gain: float | None) -> pd.DataFrame:
    """max_dollar_gain 不為 None 時先只留金額差不超過它的交易，再每個（對象, 收到）只留我方 ΔE 最大的一筆，取前 top 筆；
    fill／drop 的缺值為 None。"""
    out = pool if max_dollar_gain is None else pool[pool["dollar_diff"] <= max_dollar_gain]
    out = out.drop_duplicates(["team", "get"]).head(top).reset_index(drop=True)
    for col in ("fill", "drop"):
        out[col] = out[col].astype(object).where(out[col].notna(), None)
    return out
```

- [ ] **Step 5: 更新 C spec §5.2**

`docs/superpowers/specs/2026-10-03-waiver-trade-design.md` §5.2 的這一行：

```markdown
- 交易後 T 隊陣容同步更新（影響我隊對 T 的勝率）；T 隊不補人、不丟人。
```

換成：

```markdown
- 交易後 T 隊陣容同步更新（影響我隊對 T 的勝率）。原本 T 隊不補人、不丟人；2026-10-04 起改為雙方對稱平衡：T 收到的人比給出的多時，丟掉讓 T 的 E 最大的一人；給出的比收到的多時，補上 T 的最佳自由球員（都依 T 自己的 E）。我隊 ΔE 以 T 平衡後的陣容計算，每筆另算對方 ΔE（見 `2026-10-04-win-win-trades-design.md` §3.1）。
```

- [ ] **Step 6: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_moves_search.py tests/test_analysis_moves_report.py tests/test_analysis_moves_store.py tests/test_analysis_moves_run.py tests/test_analysis_moves_state.py -v`
Expected: PASS（`compute`、`write_moves`、`render_report` 還沒改，既有的報告、寫入與 run 測試照舊通過）。

- [ ] **Step 7: Commit**

```bash
git add analysis/moves.py tests/test_analysis_moves_search.py docs/superpowers/specs/2026-10-03-waiver-trade-design.md
git commit -m "feat(moves): opponent delta with symmetric roster balancing

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: 雙贏與接近等值兩張表、寫入與報告

**Files:**
- Modify: `analysis/moves.py`（`_top_trades` 到 `compute`；`write_moves` 的 `moves_trade` INSERT；`render_report` 的交易段落）
- Modify: `README.md`（`nba-analysis moves` 那一列）
- Modify: `docs/superpowers/specs/2026-10-03-waiver-trade-design.md`（狀態、§5.2、§5.3）
- Modify: `docs/superpowers/specs/2026-10-04-win-win-trades-design.md`（狀態）
- Test: `tests/test_analysis_moves_search.py`、`tests/test_analysis_moves_report.py`、`tests/test_analysis_moves_store.py`、`tests/test_analysis_moves_run.py`

**Interfaces:**
- Consumes: Task 1 的 `projection.moves_trade.opp_delta` 與 `kind = 'win_win'`；Task 2 的 `moves._trade_pool(state)`（欄位 `TRADE_COLUMNS`，含 `opp_delta`）。
- Produces:
  - `moves._top_trades(pool: pd.DataFrame, top: int) -> pd.DataFrame`：pool 已篩選；每個（team, get）留第一筆（我方 ΔE 最大）後取前 top（原本的 `max_dollar_gain` 參數移除）。
  - `moves.win_win_trades(pool: pd.DataFrame, top: int = TRADE_TOP) -> pd.DataFrame`、`moves.near_even_trades(pool: pd.DataFrame, top: int = TRADE_TOP) -> pd.DataFrame`。
  - `moves.trades(state: LeagueState, top: int = TRADE_TOP) -> pd.DataFrame`（原本的 `max_dollar_gain` 參數移除）。
  - `moves.Moves(state, expected_wins, category_rates, waiver, win_win, near_even, rosters_dirty)`：欄位 `trades` 改名為 `win_win`。
  - `write_moves` 每次寫 `kind = 'win_win'` 與 `'near_even'` 兩組（各自 rank 從 1 起），每列都有 `opp_delta`；不再寫 `main`。

- [ ] **Step 1: 寫失敗的測試**

**(a)** `tests/test_analysis_moves_search.py`：把既有的 `test_trades_max_dollar_gain_filters` 整段換成下面的 `test_near_even_filters_by_dollar_diff`，並在檔尾加上其餘測試：

```python
def test_near_even_filters_by_dollar_diff():
    s = state({"a1": flat(0), "a2": flat(0), "b1": flat(4), "b2": flat(3)}, {"A": ["a1", "a2"], "B": ["b1", "b2"]}, [],
              {"a1": 10.0, "a2": 10.0, "b1": 30.0, "b2": 12.0})
    pool = moves._trade_pool(s)
    near = moves.near_even_trades(pool, top=1000)
    assert (pool["dollar_diff"] > 5.0).any() and not near.empty
    assert (near["dollar_diff"] <= 5.0).all() and set(near["get"]) == {("b2",)}
```

```python
def pool_of(deltas, opp, dollars) -> pd.DataFrame:
    n = len(deltas)
    return pd.DataFrame({"team": ["B"] * n, "give": [(f"a{i}",) for i in range(n)], "get": [(f"b{i}",) for i in range(n)],
                         "fill": [np.nan] * n, "drop": [np.nan] * n, "delta": deltas, "opp_delta": opp,
                         "gain_cat": ["pts"] * n, "loss_cat": ["—"] * n, "dollar_diff": dollars})


def test_win_win_keeps_non_negative_opponent_delta_in_order():
    pool = pool_of([0.5, 0.4, 0.3, 0.2], [-0.01, 0.0, 0.3, 0.1], [50.0, 0.0, 5.0, 6.0])
    out = moves.win_win_trades(pool)
    assert list(out["get"]) == [("b1",), ("b2",), ("b3",)] and list(out["opp_delta"]) == [0.0, 0.3, 0.1]
    assert out["fill"].tolist() == [None] * 3 and out["drop"].tolist() == [None] * 3
    assert list(moves.win_win_trades(pool, top=2)["get"]) == [("b1",), ("b2",)]


def test_near_even_rule_unchanged_and_carries_opp_delta():
    pool = pool_of([0.5, 0.4, 0.3, 0.2], [-0.01, 0.0, 0.3, 0.1], [50.0, 0.0, 5.0, 6.0])
    out = moves.near_even_trades(pool)
    assert list(out["get"]) == [("b1",), ("b2",)] and list(out["opp_delta"]) == [0.0, 0.3]
    assert list(out.columns) == moves.TRADE_COLUMNS
    assert list(moves.near_even_trades(pool, top=1)["get"]) == [("b1",)]


def test_tables_filter_before_dedupe():
    # 同一個（對象, 收到）有三種給法：我方 ΔE 最大的 a0 讓對方變差、金額差也大；a1 雙贏又接近等值；a2 也符合但我方 ΔE 較小
    pool = pool_of([0.5, 0.3, 0.25, 0.2], [-0.1, 0.1, 0.3, 0.2], [20.0, 1.0, 0.0, 0.0])
    pool["get"] = [("b0",), ("b0",), ("b0",), ("b3",)]
    for table in (moves.win_win_trades(pool), moves.near_even_trades(pool)):
        assert list(zip(table["give"], table["get"])) == [(("a1",), ("b0",)), (("a3",), ("b3",))]
```

**(b)** `tests/test_analysis_moves_report.py`：把 `test_render_report_sections` 與 `test_compute_cuts_both_tables_from_the_full_pool` 兩段（第 22–52 行）整段換成：

```python
def win_win_state():
    def only(**kw):
        v = [0.0] * C
        for cat, amount in kw.items():
            v[CATEGORIES.index(cat)] = amount
        return v

    # A 只有籃板、B 只有助攻：互換一人後兩隊都更平均，對第三隊 C 都變好（雙贏）
    x = pd.DataFrame({"a1": only(reb=2), "a2": only(reb=2), "b1": only(ast=2), "b2": only(ast=2), "c1": [0.0] * C,
                      "f": only(stl=0.5)}).T
    x.columns = list(CATEGORIES)
    return moves.LeagueState(x=x, dollars=pd.Series({"a1": 5.0, "a2": 5.0, "b1": 8.0, "b2": 20.0, "c1": 1.0, "f": 0.0}),
                             teams={"A": ["a1", "a2"], "B": ["b1", "b2"], "C": ["c1"]}, me="A", free_agents=["f"],
                             tau2=np.ones(C), variance_scale=2.5, source="B 季中快照 2026-11-03", missing=[("ghost", "B")])


def test_render_report_sections():
    names = pd.Series({"a1": "Alpha", "a2": "Apex", "b1": "Bravo", "b2": "Brick", "c1": "Charlie", "f": "Foxtrot",
                       "ghost": "Ghost"})
    m = moves.compute(win_win_state(), True)
    text = moves.render_report(m, names, date(2026, 11, 4))
    for expected in ("# 2026-11-04 Waiver 與交易建議", "B 季中快照 2026-11-03", "league/rosters.csv 有未 commit 的修改",
                     "- 波動倍數 k：2.5", "## 我隊目前戰力", "## Waiver 建議", "## 雙贏交易", "## 名單上找不到預測的球員",
                     "Ghost（B，ghost）"):
        assert expected in text
    assert "## 交易建議" not in text
    assert text.index("## 雙贏交易") < text.index("## 接近等值的交易（金額差 ≤ +$5）") < text.index("## 名單上找不到預測的球員")
    header = "| 對象 | 給出 | 收到 | 補入 | 丟掉 | ΔE | 對方 ΔE | 改善最多 | 變差最多 | 金額差 |"
    assert text.count(header) == 2
    win = text.split("## 雙贏交易")[1].split("## 接近等值")[0]
    near = text.split("## 接近等值的交易（金額差 ≤ +$5）")[1].split("## 名單上")[0]
    r = m.win_win.iloc[0]
    assert f"| {r.delta:+.3f} | {r.opp_delta:+.3f} |" in win and "Brick" in win and "Bravo" in win
    assert "Bravo" in near and "Brick" not in near  # b2 金額差 +15 超過門檻


def test_render_report_empty_trade_tables():
    text = moves.render_report(moves.compute(small_state(), False), pd.Series(dtype=str), date(2026, 11, 4))
    win = text.split("## 雙贏交易")[1].split("## 接近等值")[0]
    near = text.split("## 接近等值的交易（金額差 ≤ +$5）")[1].split("## 名單上")[0]
    assert "（沒有雙贏的交易）" in win  # 只有兩隊時一方變好另一方必變差
    assert "（沒有能提升的交易）" in near  # b1 金額差 +8 超過門檻


def test_compute_cuts_both_tables_from_the_full_pool():
    rng = np.random.default_rng(1)
    teams = {t: [f"{t}{i}" for i in range(6)] for t in "ABC"}
    ids = [p for v in teams.values() for p in v] + ["f"]
    x = pd.DataFrame(rng.normal(0, 3, (len(ids), C)), index=ids, columns=list(CATEGORIES))
    s = moves.LeagueState(x=x, dollars=pd.Series(rng.uniform(0, 30, len(ids)), index=ids), teams=teams, me="A",
                          free_agents=["f"], tau2=np.ones(C) * 20, variance_scale=2.0, source="t", missing=[])
    m = moves.compute(s, False)
    e, cats = moves.current(s)
    assert m.state is s and m.expected_wins == e and m.category_rates.equals(cats) and m.rosters_dirty is False
    assert m.waiver.equals(moves.waiver(s))
    pool = moves._trade_pool(s)
    keys = ["team", "give", "get", "delta", "opp_delta", "dollar_diff"]
    win = pool[pool["opp_delta"] >= 0].drop_duplicates(["team", "get"]).head(moves.TRADE_TOP).reset_index(drop=True)
    near = pool[pool["dollar_diff"] <= moves.NEAR_EVEN_MAX].drop_duplicates(["team", "get"]).head(moves.TRADE_TOP).reset_index(drop=True)
    assert len(win) > 0 and len(near) > 0
    assert m.win_win[keys].equals(win[keys]) and m.near_even[keys].equals(near[keys])
    # 先篩選再去重：有些（對象, 收到）我方 ΔE 最大的給法讓對方變差，但另一種給法雙贏，仍要列在雙贏表
    best = {(r.team, r.get): r for r in pool.drop_duplicates(["team", "get"]).itertuples(index=False)}
    rescued = [r for r in m.win_win.itertuples(index=False) if best[(r.team, r.get)].opp_delta < 0]
    assert rescued and all(r.opp_delta >= 0 and r.give != best[(r.team, r.get)].give for r in rescued)
    assert list(m.win_win.columns) == list(m.near_even.columns) == moves.TRADE_COLUMNS
```

**(c)** `tests/test_analysis_moves_store.py`：`sample` 函式中 `main = ...` 到 `return` 換成：

```python
    win = pd.DataFrame({"team": ["B"], "give": [("a1",)], "get": [("b1", "b2")], "fill": [None], "drop": ["a2"],
                        "delta": [0.3], "opp_delta": [0.05], "gain_cat": ["reb"], "loss_cat": ["—"], "dollar_diff": [7.5]})
    near = pd.DataFrame({"team": ["B"], "give": [("a1",)], "get": [("b3",)], "fill": ["f1"], "drop": [None],
                         "delta": [0.2], "opp_delta": [-0.1], "gain_cat": ["ast"], "loss_cat": ["stl"], "dollar_diff": [-2.0]})
    if empty:
        waiver, win, near = waiver.iloc[0:0], win.iloc[0:0], near.iloc[0:0]
    return moves.Moves(state, 5.5, pd.Series(0.5, index=list(CATEGORIES)), waiver, win, near, True)
```

並把 `test_write_moves_inserts_one_set` 中 `moves_trade` 的斷言換成：

```python
    assert conn.execute("SELECT kind, rank, team, give_ids, get_ids, fill_id, drop_id, delta, opp_delta, gain_cat, "
                        "loss_cat, dollar_diff FROM projection.moves_trade WHERE run_id = %s ORDER BY kind, rank",
                        (run_id,)).fetchall() == [
        ("near_even", 1, "B", ["a1"], ["b3"], "f1", None, 0.2, -0.1, "ast", "stl", -2.0),
        ("win_win", 1, "B", ["a1"], ["b1", "b2"], None, "a2", 0.3, 0.05, "reb", None, 7.5)]
```

**(d)** `tests/test_analysis_moves_run.py` 的 `test_run_writes_a_set_per_team`：

第 78 行換成（每隊只有一人時只有 1 換 1，我隊拿到更好的人、對方必變差，所以雙贏表可能是空的；接近等值表一定有資料）：

```python
    assert len(m.waiver) > 0 and len(m.near_even) > 0
```

第 91–93 行換成：

```python
    kinds = dict(conn.execute("SELECT kind, count(*) FROM projection.moves_trade WHERE run_id = %s GROUP BY kind",
                              (run_id,)).fetchall())
    assert "main" not in kinds
    assert kinds.get("win_win", 0) == len(m.win_win) and kinds.get("near_even", 0) == len(m.near_even)
    assert conn.execute("SELECT count(*) FROM projection.moves_trade WHERE opp_delta IS NULL").fetchone() == (0,)
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_moves_search.py tests/test_analysis_moves_report.py tests/test_analysis_moves_store.py tests/test_analysis_moves_run.py -v`
Expected: FAIL — `AttributeError: module 'analysis.moves' has no attribute 'win_win_trades'`／`'near_even_trades'`、`'Moves' object has no attribute 'win_win'`、報告找不到「## 雙贏交易」、`moves_trade` 寫入的是 `main` 且 `opp_delta` 為 NULL。

- [ ] **Step 3: 實作兩張表與 `compute`**

`analysis/moves.py` 從 `def _top_trades` 起、到 `compute` 結尾（`_top_trades(pool, TRADE_TOP, NEAR_EVEN_MAX), rosters_dirty)`）整段換成：

```python
def _top_trades(pool: pd.DataFrame, top: int) -> pd.DataFrame:
    """pool（已依我方 ΔE 由大到小排序、已套用該表的條件）每個（對象, 收到）只留我方 ΔE 最大的一筆後的前 top 筆
    （先篩選、再去重，win-win spec §3.1）；fill／drop 的缺值為 None。"""
    out = pool.drop_duplicates(["team", "get"]).head(top).reset_index(drop=True)
    for col in ("fill", "drop"):
        out[col] = out[col].astype(object).where(out[col].notna(), None)
    return out


def win_win_trades(pool: pd.DataFrame, top: int = TRADE_TOP) -> pd.DataFrame:
    """雙贏表（win-win spec §3.2）：我方 ΔE > 0（pool 已保證）且對方 ΔE ≥ 0，依我方 ΔE 取前 top 筆。"""
    return _top_trades(pool[pool["opp_delta"] >= 0], top)


def near_even_trades(pool: pd.DataFrame, top: int = TRADE_TOP) -> pd.DataFrame:
    """接近等值表（win-win spec §3.2）：我方 ΔE > 0（pool 已保證）且金額差 ≤ NEAR_EVEN_MAX，依我方 ΔE 取前 top 筆。"""
    return _top_trades(pool[pool["dollar_diff"] <= NEAR_EVEN_MAX], top)


def trades(state: LeagueState, top: int = TRADE_TOP) -> pd.DataFrame:
    """不套用兩張表的條件、只去重後的交易（我方 ΔE > 0）前 top 筆。"""
    return _top_trades(_trade_pool(state), top)


@dataclass(frozen=True)
class Moves:
    """一次計算的完整結果；報告與資料庫共用（web spec §3）。"""
    state: LeagueState
    expected_wins: float
    category_rates: pd.Series
    waiver: pd.DataFrame
    win_win: pd.DataFrame
    near_even: pd.DataFrame
    rosters_dirty: bool


def compute(state: LeagueState, rosters_dirty: bool) -> Moves:
    """算一次：該隊戰力、waiver、雙贏與接近等值交易（C spec §5、win-win spec §3.2）；交易只搜尋一次，兩張表由同一份結果切出。"""
    e, cats = current(state)
    pool = _trade_pool(state)
    return Moves(state, e, cats, waiver(state), win_win_trades(pool), near_even_trades(pool), rosters_dirty)
```

- [ ] **Step 4: 實作寫入**

`write_moves` 中 `moves_trade` 的 `cur.executemany(...)` 整段換成：

```python
            cur.executemany(
                "INSERT INTO projection.moves_trade (run_id, kind, rank, team, give_ids, get_ids, fill_id, drop_id, "
                "delta, opp_delta, gain_cat, loss_cat, dollar_diff) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [(run_id, kind, i, r.team, list(r.give), list(r.get), r.fill, r.drop, float(r.delta), float(r.opp_delta),
                  _category(r.gain_cat), _category(r.loss_cat), float(r.dollar_diff))
                 for kind, df in (("win_win", m.win_win), ("near_even", m.near_even))
                 for i, r in enumerate(df.itertuples(index=False), start=1)],
            )
```

- [ ] **Step 5: 實作報告**

`render_report` 的 docstring 改成 `"""報告（C spec §5.3；交易兩節見 win-win spec §3.4）。"""`，並把交易段落的 `for title, df in (...)` 迴圈（4 行到 `["| （沒有能提升的交易） | | | | | | | | |"]` 為止）整段換成：

```python
    for title, df, empty in (("雙贏交易", m.win_win, "（沒有雙贏的交易）"),
                             (f"接近等值的交易（金額差 ≤ +${NEAR_EVEN_MAX:.0f}）", m.near_even, "（沒有能提升的交易）")):
        lines += ["", f"## {title}", "", "| 對象 | 給出 | 收到 | 補入 | 丟掉 | ΔE | 對方 ΔE | 改善最多 | 變差最多 | 金額差 |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        lines += [f"| {r.team} | {_names(r.give, names)} | {_names(r.get, names)} | {_names([r.fill], names) or '—'} | "
                  f"{_names([r.drop], names) or '—'} | {r.delta:+.3f} | {r.opp_delta:+.3f} | {r.gain_cat} | {r.loss_cat} | "
                  f"{r.dollar_diff:+.1f} |"
                  for r in df.itertuples(index=False)] or [f"| {empty} | | | | | | | | | |"]
```

- [ ] **Step 6: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_moves_search.py tests/test_analysis_moves_report.py tests/test_analysis_moves_store.py tests/test_analysis_moves_run.py tests/test_analysis_moves_state.py tests/test_migrations.py -v`
Expected: PASS

Run: `grep -rn "m\.trades\|\"main\"\|'main'\|max_dollar_gain" analysis ingest`
Expected: 沒有任何輸出（`analysis/`、`ingest/` 不再寫 `main`、不再用 `m.trades` 或 `max_dollar_gain`）。

- [ ] **Step 7: 更新文件**

1. `README.md` 中 `nba-analysis moves` 那一列，把

```markdown
交易分兩張表：全部交易（每個對象、收到組合只留最佳一筆）與金額差 ≤ +$5 的接近等值交易；
```

換成

```markdown
交易分兩張表：雙贏交易（我方 ΔE > 0 且對方 ΔE ≥ 0）與金額差 ≤ +$5 的接近等值交易，各表先篩選、再對每個對象與收到組合只留我方 ΔE 最大的一筆，兩張表都附對方 ΔE（雙方都做名單平衡；設計：`docs/superpowers/specs/2026-10-04-win-win-trades-design.md`）；
```

2. `docs/superpowers/specs/2026-10-03-waiver-trade-design.md`：
   - 第 4 行 `- 狀態：已實作` 換成：

     ```markdown
     - 狀態：已實作；2026-10-04 起 §5.2、§5.3 的交易搜尋與交易表改依 `2026-10-04-win-win-trades-design.md`
     ```
   - §5.2 的這一行之後：

     ```markdown
     - 另列「接近等值的交易」：同樣去重後，只留金額差 ≤ +$5 的交易，取 ΔE 前 30 名。
     ```

     新增一行：

     ```markdown
     - 2026-10-04 起拿掉上述不限佔優程度的主表，改為「雙贏」表：只留我方 ΔE > 0 且對方 ΔE ≥ 0 的交易，取我方 ΔE 前 30 名（資料庫 `kind = 'win_win'`；舊的 `main` 列保留不改寫）。兩張表都改為先篩選、再去重：在符合條件的給法中，每個「對象 × 收到」只留我方 ΔE 最大的一筆；接近等值表的條件不變。兩張表都附對方 ΔE（`opp_delta`）。見 `2026-10-04-win-win-trades-design.md` §3.2–§3.3。
     ```

   - §5.3 第 4 點換成：

     ```markdown
     4. 雙贏交易（2026-10-04 起取代原本的「交易建議」，見 `2026-10-04-win-win-trades-design.md` §3.4）：對象隊、給出、收到、補／丟的球員、ΔE、對方 ΔE、主要改善與變差類別（沒有改善或變差的類別顯示「—」）、金額差。
     ```

3. `docs/superpowers/specs/2026-10-04-win-win-trades-design.md` 第 4 行 `- 狀態：設計中` 換成 `- 狀態：已實作（分析端）`。

- [ ] **Step 8: 跑全部測試**

Run: `venv/bin/pytest -q`
Expected: 全部 PASS。

- [ ] **Step 9: Commit**

```bash
git add analysis/moves.py tests/test_analysis_moves_search.py tests/test_analysis_moves_report.py \
  tests/test_analysis_moves_store.py tests/test_analysis_moves_run.py README.md \
  docs/superpowers/specs/2026-10-03-waiver-trade-design.md docs/superpowers/specs/2026-10-04-win-win-trades-design.md
git commit -m "feat(moves): win-win and near-even trade tables with opponent delta

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## 交付後（controller 執行，不派 subagent）

- [ ] **實際資料計時（controller，在 `feat/win-win-trades` 上，Task 3 完成後、merge 前）**

只讀 dev DB，不寫入任何資料、不跑 migration、不產報告：

```bash
venv/bin/python - <<'EOF'
import time
from dataclasses import replace

from analysis import data as wh, moves
from analysis.cli import LEAGUE_PATH, PARAMS_PATH, ROSTERS_PATH
from analysis.db import connect
from analysis.league import load_league

method, k = moves.load_moves_params(PARAMS_PATH)
with connect() as conn:
    players = wh.load_players(conn)
    league = load_league(ROSTERS_PATH, LEAGUE_PATH, set(players["player_id"]))
    state = moves.load_state(conn, 2027, league, method, k, players)
    conn.rollback()
start = time.perf_counter()
results = [moves.compute(replace(state, me=team), False) for team in state.teams]
print(f"12 隊 compute：{time.perf_counter() - start:.1f} 秒（目標 ≤ 60 秒，原本約 17 秒）")
for m in results:
    print(m.state.me, "雙贏", len(m.win_win), "接近等值", len(m.near_even),
          "雙贏最大 ΔE", round(float(m.win_win["delta"].max()), 3) if len(m.win_win) else None)
EOF
```

- 超過 60 秒：**停下**，把時間給使用者決定。
- 計畫階段以合成資料（12 隊 × 13 人、300 名自由球員）試算：舊版約 16 秒、本計畫的版本（pool 不去重、金額差向量化）約 12 秒；實際資料若明顯更慢，同樣停下回報。
- 同時看各隊雙贏表筆數，一併回報使用者（若多數隊伍是 0 或個位數，特別註明）。

- [ ] **merge 後（使用者決定何時執行）**：`venv/bin/nba db up`（套用 `0009`）→ `venv/bin/nba-analysis moves --season 2027`（寫入第一組 `win_win`／`opp_delta`）。API 端（`nba-fantasy-web`）依 spec §4 處理只有舊 `main` 資料的情況，所以先後順序不影響網頁不壞，但要看到雙贏表需要先完成這兩步。

## 待使用者確認

1. **「雙方不能補同一位自由球員」實際上不會發生**：目前只有 1 換 1、2 換 1、1 換 2 三種組合，同一筆交易最多只有一方缺人（2 換 1 我方補、對方丟；1 換 2 我方丟、對方補），所以本計畫依「同一筆交易內」解讀，這條規則自動成立，不寫額外的排除邏輯。結果是：1 換 2 時，對方可以補到「我方在 2 換 1 時也會補的那位」自由球員（不同筆交易）。如果你的意思是「對方永遠不能選我方的最佳自由球員」（跨交易排除），需要改規則。
2. **對方補／丟的是誰不保存、不顯示**：spec 只要求對方 ΔE，所以對方的補人與丟人只用來計算，不寫入資料庫、不出現在報告與網頁。若要讓使用者看到「對方會丟誰／補誰」，需要另加欄位（資料表、API、網頁都要改）。
3. **（已決定，2026-10-04）先篩選、再去重**：使用者決定每張表先套用自己的條件，再在符合條件的給法中每個「對象 × 收到」只留我方 ΔE 最大的一筆（spec §3.1 已更新），本計畫已照此實作（Task 2 的 `_trade_pool` 不去重、`_top_trades` 篩選後去重；Task 3 `test_tables_filter_before_dedupe`、`test_compute_cuts_both_tables_from_the_full_pool`）。
4. **對方丟人與補人的細節（與我方對稱）**：對方丟人只從「原本的非 IL 球員、扣掉這筆換出去的人」中選，剛收到的人不會被丟；對方的最佳自由球員以「交易前的陣容加入該球員」時對方的 E 判斷，不依每筆交易重選。這與我方現行規則相同；若希望對方依交易後的陣容重新挑選補人，需要你決定（計算量會增加）。
