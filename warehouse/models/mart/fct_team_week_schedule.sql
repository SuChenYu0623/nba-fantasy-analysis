-- 含未開打的比賽，用來推算每位球員每週可出賽場數。
with games as (
    select season, game_date_et, home_team_id, away_team_id
    from {{ ref('stg_games') }}
    where game_type in ('regular', 'cup_group', 'cup_knockout')
      and status not in ('STATUS_POSTPONED', 'STATUS_CANCELED')
),

team_games as (
    select season, game_date_et, home_team_id as team_id from games
    union all
    select season, game_date_et, away_team_id from games
),

-- NBA Cup 淘汰賽對手未定時 ESPN 用佔位 team id（-1、-2…），不是真實球隊
real_team_games as (
    select * from team_games where team_id not like '-%'
)

select
    tg.season,
    w.week_num,
    tg.team_id,
    count(*) as games_scheduled
from real_team_games tg
join {{ ref('dim_fantasy_week') }} w
    on w.season = tg.season
   and tg.game_date_et between w.start_date and w.end_date
group by tg.season, w.week_num, tg.team_id
