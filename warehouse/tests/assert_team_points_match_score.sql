{{ config(severity='warn') }}
-- 以警告呈現：ESPN 可能漏掉某位球員的成績（例如沒有 athlete id 的列），此時球員加總會少於比分。
-- 每場已完賽比賽：各隊球員得分加總必須等於比分。
with player_points as (
    select event_id, team_id, sum(coalesce(pts, 0)) as pts
    from {{ ref('stg_player_games') }}
    group by event_id, team_id
),

scores as (
    select event_id, home_team_id as team_id, home_score as score from {{ ref('stg_games') }} where is_completed
    union all
    select event_id, away_team_id, away_score from {{ ref('stg_games') }} where is_completed
)

select p.event_id, p.team_id, p.pts, s.score
from player_points p
join scores s using (event_id, team_id)
where p.pts <> s.score
