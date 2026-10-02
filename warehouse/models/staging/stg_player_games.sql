-- 每場比賽取最新抓取的 summary；stats 陣列依 keys 的順序對應欄位。
with latest as (
    select distinct on (event_id)
        event_id,
        payload
    from {{ source('raw', 'espn_game_summary') }}
    order by event_id, fetched_at desc, id desc
),

athletes as (
    select
        l.event_id,
        t.value->'team'->>'id' as team_id,
        t.value->'statistics'->0->'keys' as stat_keys,
        a.value as athlete
    from latest l
    cross join lateral jsonb_array_elements(l.payload->'boxscore'->'players') as t(value)
    cross join lateral jsonb_array_elements(t.value->'statistics'->0->'athletes') as a(value)
    where a.value->'athlete'->>'id' is not null  -- ESPN 偶爾列出沒有 id 的球員，成績為空或 '--'，即使實際有上場（見 spec 6.1）
),

keyed as (
    select
        event_id,
        team_id,
        athlete,
        (
            select jsonb_object_agg(k.name, athlete->'stats'->>(k.pos::int - 1))
            from jsonb_array_elements_text(stat_keys) with ordinality as k(name, pos)
        ) as s
    from athletes
),

parsed as (
    select
        event_id,
        athlete->'athlete'->>'id' as player_id,
        athlete->'athlete'->>'displayName' as display_name,
        athlete->'athlete'->'position'->>'abbreviation' as position,
        team_id,
        coalesce((athlete->>'starter')::boolean, false) as starter,
        coalesce((athlete->>'didNotPlay')::boolean, false)
            or jsonb_array_length(coalesce(athlete->'stats', '[]'::jsonb)) = 0
            or {{ to_int("s->>'minutes'") }} is null as did_not_play,
        {{ to_int("s->>'minutes'") }} as minutes,
        {{ to_int("split_part(s->>'fieldGoalsMade-fieldGoalsAttempted', '-', 1)") }} as fgm,
        {{ to_int("split_part(s->>'fieldGoalsMade-fieldGoalsAttempted', '-', 2)") }} as fga,
        {{ to_int("split_part(s->>'freeThrowsMade-freeThrowsAttempted', '-', 1)") }} as ftm,
        {{ to_int("split_part(s->>'freeThrowsMade-freeThrowsAttempted', '-', 2)") }} as fta,
        {{ to_int("split_part(s->>'threePointFieldGoalsMade-threePointFieldGoalsAttempted', '-', 1)") }} as tpm,
        {{ to_int("split_part(s->>'threePointFieldGoalsMade-threePointFieldGoalsAttempted', '-', 2)") }} as tpa,
        {{ to_int("s->>'points'") }} as pts,
        {{ to_int("s->>'rebounds'") }} as reb,
        {{ to_int("s->>'assists'") }} as ast,
        {{ to_int("s->>'steals'") }} as stl,
        {{ to_int("s->>'blocks'") }} as blk,
        {{ to_int("s->>'turnovers'") }} as tov,
        {{ to_int("s->>'offensiveRebounds'") }} as oreb,
        {{ to_int("s->>'defensiveRebounds'") }} as dreb,
        {{ to_int("s->>'fouls'") }} as pf,
        {{ to_int("s->>'plusMinus'") }} as plus_minus
    from keyed
)

select
    *,
    (
        (case when coalesce(pts, 0) >= 10 then 1 else 0 end)
        + (case when coalesce(reb, 0) >= 10 then 1 else 0 end)
        + (case when coalesce(ast, 0) >= 10 then 1 else 0 end)
        + (case when coalesce(stl, 0) >= 10 then 1 else 0 end)
        + (case when coalesce(blk, 0) >= 10 then 1 else 0 end)
    ) >= 2 as is_double_double
from parsed
