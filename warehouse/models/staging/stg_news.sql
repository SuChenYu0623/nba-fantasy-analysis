with articles as (
    select distinct on (a.value->>'id')
        a.value as article
    from {{ source('raw', 'espn_news') }} r
    cross join lateral jsonb_array_elements(r.payload->'articles') as a(value)
    where a.value->>'id' is not null
    order by a.value->>'id', r.fetched_at desc, r.id desc
)

select
    article->>'id' as article_id,
    (article->>'published')::timestamptz as published_at,
    article->>'headline' as headline,
    article->>'description' as description,
    article->>'type' as article_type
from articles
