{{ config(materialized='ephemeral') }}

-- 同一篇文章可能在多次快照中出現，取最新抓取的版本。
select distinct on (a.value->>'id')
    a.value as article
from {{ source('raw', 'espn_news') }} r
cross join lateral jsonb_array_elements(r.payload->'articles') as a(value)
where a.value->>'id' is not null
order by a.value->>'id', r.fetched_at desc, r.id desc
