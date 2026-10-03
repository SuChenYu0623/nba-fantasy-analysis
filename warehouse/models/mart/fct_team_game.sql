-- 一支球隊 × 一場比賽，含未開打的賽程；比賽類型同 fct_player_game。
with games as (
    select event_id, season, game_date_et, home_team_id, away_team_id
    from {{ ref('stg_games') }}
    where game_type in ('regular', 'cup_group', 'cup_knockout')
      and status not in ('STATUS_POSTPONED', 'STATUS_CANCELED')
),

team_games as (
    select event_id, season, game_date_et, home_team_id as team_id from games
    union all
    select event_id, season, game_date_et, away_team_id from games
)

-- NBA Cup 淘汰賽對手未定時 ESPN 用佔位 team id（-1、-2…），不是真實球隊
select season, event_id, game_date_et, team_id
from team_games
where team_id not like '-%'
