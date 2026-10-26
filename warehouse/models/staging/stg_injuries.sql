-- 每個美東日期取最後一次快照；ESPN 傷病資料的 athlete 沒有 id，從球員頁連結解析。
with snapshots as (
    select distinct on ((fetched_at at time zone 'America/New_York')::date)
        (fetched_at at time zone 'America/New_York')::date as snapshot_date,
        payload
    from {{ source('raw', 'espn_injuries') }}
    order by (fetched_at at time zone 'America/New_York')::date, fetched_at desc, id desc
),

entries as (
    select
        s.snapshot_date,
        t.value->>'id' as team_id,
        i.value as injury
    from snapshots s
    cross join lateral jsonb_array_elements(s.payload->'injuries') as t(value)
    cross join lateral jsonb_array_elements(t.value->'injuries') as i(value)
),

parsed as (
    select
        snapshot_date,
        substring(injury->'athlete'->'links'->0->>'href' from '/id/([0-9]+)') as player_id,
        team_id,
        injury->>'status' as status,
        injury->>'shortComment' as short_comment,
        injury->>'longComment' as long_comment,
        -- 格式不對（空字串、TBD）的值當 NULL，避免整個 dbt run 失敗
        case when injury->'details'->>'returnDate' ~ '^\d{4}-\d{2}-\d{2}'
             then left(injury->'details'->>'returnDate', 10)::date end as return_date,
        injury->'details'->'fantasyStatus'->>'abbreviation' as fantasy_status,
        (injury->>'date')::timestamptz as espn_updated_at
    from entries
)

select distinct on (snapshot_date, player_id) *
from parsed
where player_id is not null
order by snapshot_date, player_id, espn_updated_at desc nulls last
