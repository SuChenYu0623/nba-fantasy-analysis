-- stg_players 只含目前名單上的球員；退役、未簽約、海外球員只能從 box score 取名字。
-- 名字優先用目前名單，其次是該球員最近一場（start_time_utc）box score 上的名字。
with box_names as (
    select distinct on (pg.player_id)
        pg.player_id,
        pg.display_name
    from {{ ref('stg_player_games') }} pg
    join {{ ref('stg_games') }} g using (event_id)
    where pg.display_name is not null
    order by pg.player_id, g.start_time_utc desc, pg.event_id desc
),

last_games as (
    select pg.player_id, max(g.game_date_et) as last_game_date
    from {{ ref('stg_player_games') }} pg
    join {{ ref('stg_games') }} g using (event_id)
    group by pg.player_id
),

ids as (
    select player_id from {{ ref('stg_players') }}
    union
    select player_id from {{ ref('stg_player_games') }}
)

select
    i.player_id,
    coalesce(p.display_name, b.display_name) as display_name,
    p.team_id as current_team_id,
    p.position,
    p.jersey,
    l.last_game_date,
    p.player_id is not null as on_current_roster
from ids i
left join {{ ref('stg_players') }} p using (player_id)
left join box_names b using (player_id)
left join last_games l using (player_id)
