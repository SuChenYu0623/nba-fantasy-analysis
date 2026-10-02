-- 每隊取最新名單；同一球員出現在多隊（交易後兩隊名單抓取時間不同）時，取較新抓取的球隊。
with latest as (
    select distinct on (team_id)
        team_id,
        fetched_at,
        payload
    from {{ source('raw', 'espn_team_roster') }}
    order by team_id, fetched_at desc, id desc
),

athletes as (
    select l.team_id, l.fetched_at, a.value as athlete
    from latest l
    cross join lateral jsonb_array_elements(l.payload->'athletes') as a(value)
)

select distinct on (athlete->>'id')
    athlete->>'id' as player_id,
    athlete->>'displayName' as display_name,
    team_id,
    athlete->'position'->>'abbreviation' as position,
    athlete->>'jersey' as jersey
from athletes
order by athlete->>'id', fetched_at desc
