-- 比賽類型只能從 scoreboard 判斷（summary header 沒有 type／notes）。
-- 同一場比賽出現在多天的 scoreboard 時（延期），取最新抓取的一筆。
with events as (
    select distinct on (e.value->>'id')
        e.value as ev
    from {{ source('raw', 'espn_scoreboard') }} s
    cross join lateral jsonb_array_elements(s.payload->'events') as e(value)
    order by e.value->>'id', s.fetched_at desc, s.id desc
),

parsed as (
    select
        ev->>'id' as event_id,
        (ev->'season'->>'year')::int as season,
        ev->'season'->>'slug' as season_slug,
        ev->'competitions'->0->'type'->>'abbreviation' as competition_type,
        coalesce(ev->'competitions'->0->'notes'->0->>'headline', '') as headline,
        (ev->>'date')::timestamptz as start_time_utc,
        ev->'status'->'type'->>'name' as status,
        coalesce((ev->'status'->'type'->>'completed')::boolean, false) as is_completed,
        jsonb_path_query_first(ev, '$.competitions[0].competitors[*] ? (@.homeAway == "home")') as home,
        jsonb_path_query_first(ev, '$.competitions[0].competitors[*] ? (@.homeAway == "away")') as away
    from events
)

select
    event_id,
    season,
    start_time_utc,
    (start_time_utc at time zone 'America/New_York')::date as game_date_et,
    home->'team'->>'id' as home_team_id,
    away->'team'->>'id' as away_team_id,
    case when is_completed then {{ to_int("home->>'score'") }} end as home_score,
    case when is_completed then {{ to_int("away->>'score'") }} end as away_score,
    status,
    is_completed,
    case
        when season_slug = 'preseason' then 'preseason'
        when season_slug = 'play-in-season' then 'playin'
        when season_slug = 'post-season' then 'playoff'
        when competition_type = 'ALLSTAR' then 'allstar'
        when competition_type = 'CC' then 'cup_final'
        when headline like 'NBA Cup - Group Play%' then 'cup_group'
        when headline like 'NBA Cup - Quarterfinals%' or headline like 'NBA Cup - Semifinals%' then 'cup_knockout'
        when season_slug = 'regular-season' then 'regular'
    end as game_type
from parsed
