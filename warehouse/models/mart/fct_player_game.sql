-- 只計入 fantasy 認列的比賽：一般例行賽與 NBA 盃小組賽、八強、四強；排除未上場。
select
    pg.event_id,
    pg.player_id,
    pg.team_id,
    pg.position,
    g.season,
    w.week_num,
    g.game_date_et,
    g.game_type,
    pg.minutes,
    pg.fgm,
    pg.fga,
    pg.ftm,
    pg.fta,
    pg.tpm,
    pg.tpa,
    pg.pts,
    pg.reb,
    pg.ast,
    pg.stl,
    pg.blk,
    pg.tov,
    pg.is_double_double
from {{ ref('stg_player_games') }} pg
join {{ ref('stg_games') }} g on g.event_id = pg.event_id
left join {{ ref('dim_fantasy_week') }} w
    on w.season = g.season
   and g.game_date_et between w.start_date and w.end_date
where g.game_type in ('regular', 'cup_group', 'cup_knockout')
  and not pg.did_not_play
