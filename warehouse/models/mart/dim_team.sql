-- 球隊縮寫與全名：每隊取最新抓取的 roster 回傳中的 team 物件。
select distinct on (team_id)
    team_id,
    payload->'team'->>'abbreviation' as abbreviation,
    payload->'team'->>'displayName' as display_name
from {{ source('raw', 'espn_team_roster') }}
order by team_id, fetched_at desc, id desc
