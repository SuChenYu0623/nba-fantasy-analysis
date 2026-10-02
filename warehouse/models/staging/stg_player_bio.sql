-- 出生日期：優先用 ESPN core API（raw.espn_athlete），其次是最新的現役名單。
-- ESPN 的 dateOfBirth 形如 1994-11-29T08:00Z（美西午夜），取 UTC 日期即為正確生日。
with athlete as (
    select distinct on (athlete_id)
        athlete_id as player_id,
        payload->>'dateOfBirth' as dob,
        1 as priority
    from {{ source('raw', 'espn_athlete') }}
    order by athlete_id, fetched_at desc, id desc
),

latest_rosters as (
    select distinct on (team_id) team_id, fetched_at, payload
    from {{ source('raw', 'espn_team_roster') }}
    order by team_id, fetched_at desc, id desc
),

roster as (
    select distinct on (a.value->>'id')
        a.value->>'id' as player_id,
        a.value->>'dateOfBirth' as dob,
        2 as priority
    from latest_rosters r
    cross join lateral jsonb_array_elements(r.payload->'athletes') as a(value)
    order by a.value->>'id', r.fetched_at desc
)

select distinct on (player_id)
    player_id,
    ((dob)::timestamptz at time zone 'UTC')::date as birth_date
from (select * from athlete union all select * from roster) x
where dob is not null
order by player_id, priority
