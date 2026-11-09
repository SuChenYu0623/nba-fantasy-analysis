// Yahoo 對戰頁（週累計比分）解析。頁面事實（2026-11 實測，詳見 tests/fixtures/yahoo_pages.md）：
// 1. URL：/nba/<聯盟id>/matchup?week=<n>&mid1=<我隊 teamId>；對手由 Yahoo 依賽程決定，預設的 date=totals 即整週合計
// 2. 週次：#matchup_selectlist_nav 的 title 屬性為 "Week N"，與 league/weeks.csv 的 week 一致
// 3. 統計表：唯一的 table.Datatable，tbody 兩列（我隊在前）；td 依序 0 隊名、1 FGM/A、2 FG%、3 FTM/A、4 FT%、
//    5 3PTM、6 3PTA、7 3PT%、8 PTS、9 REB、10 AST、11 ST、12 BLK、13 TO、14 DD、15 贏的類別數
// 4. 賽前尚無比賽時各格是 "-"（FGM/A、FTM/A 是 "-/-"），一律當 0
(() => {
  const num = s => {
    const n = parseFloat(s);
    return Number.isNaN(n) ? 0 : n;
  };
  const pair = s => {
    const [made, att] = s.split('/');
    return [num(made), num(att)];
  };

  const title = document.querySelector('#matchup_selectlist_nav')?.getAttribute('title') ?? '';
  const parsedWeek = parseInt(title.replace(/^Week\s+/, ''), 10);
  const week = Number.isNaN(parsedWeek) ? null : parsedWeek;

  const teams = [...document.querySelectorAll('table.Datatable tbody tr')].flatMap(tr => {
    const td = [...tr.querySelectorAll('td')].map(c => c.textContent.trim());
    // 欄數不足代表頁面改版，略過該列，交給 Python 端報可讀的錯
    if (td.length < 15) return [];
    const [fgm, fga] = pair(td[1]);
    const [ftm, fta] = pair(td[3]);
    return [{
      teamName: td[0],
      stats: {
        fgm, fga, ftm, fta,
        tpm: num(td[5]), tpa: num(td[6]),
        pts: num(td[8]), reb: num(td[9]), ast: num(td[10]), stl: num(td[11]),
        blk: num(td[12]), tov: num(td[13]), dd: num(td[14]),
      },
    }];
  });

  return { week, teams };
})()
