with articles as (
    select distinct on (a.value->>'id')
        a.value as article
    from {{ source('raw', 'espn_news') }} r
    cross join lateral jsonb_array_elements(r.payload->'articles') as a(value)
    where a.value->>'id' is not null
    order by a.value->>'id', r.fetched_at desc, r.id desc
)

select distinct
    article->>'id' as article_id,
    c.value->>'athleteId' as player_id
from articles
cross join lateral jsonb_array_elements(coalesce(article->'categories', '[]'::jsonb)) as c(value)
where c.value->>'type' = 'athlete'
  and c.value->>'athleteId' is not null
