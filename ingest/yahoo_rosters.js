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

  // 目前選中的日期（頁面不帶 ?date= 時由 Yahoo 決定是哪一天）；href 為 ?date=YYYY-MM-DD
  const href = document.querySelector('#datenav li.Selected a')?.getAttribute('href') ?? '';
  const date = href.match(/date=(\d{4}-\d{2}-\d{2})/)?.[1] ?? null;

  return { teams, date };
})()
