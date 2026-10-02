-- 命中率只存分子／分母；H2H 的命中率要用整週總和相除。
select
    season,
    week_num,
    player_id,
    count(*) as games_played,
    sum(fgm) as fgm,
    sum(fga) as fga,
    sum(ftm) as ftm,
    sum(fta) as fta,
    sum(tpm) as tpm,
    sum(tpa) as tpa,
    sum(pts) as pts,
    sum(reb) as reb,
    sum(ast) as ast,
    sum(stl) as stl,
    sum(blk) as blk,
    sum(tov) as tov,
    count(*) filter (where is_double_double) as dd
from {{ ref('fct_player_game') }}
group by season, week_num, player_id
