-- 含未開打的比賽，用來推算每位球員每週可出賽場數。
select
    tg.season,
    w.week_num,
    tg.team_id,
    count(*) as games_scheduled
from {{ ref('fct_team_game') }} tg
join {{ ref('dim_fantasy_week') }} w
    on w.season = tg.season
   and tg.game_date_et between w.start_date and w.end_date
group by tg.season, w.week_num, tg.team_id
