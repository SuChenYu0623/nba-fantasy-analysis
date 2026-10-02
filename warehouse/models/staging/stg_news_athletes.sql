select distinct
    article->>'id' as article_id,
    c.value->>'athleteId' as player_id
from {{ ref('stg_news_articles') }}
cross join lateral jsonb_array_elements(coalesce(article->'categories', '[]'::jsonb)) as c(value)
where c.value->>'type' = 'athlete'
  and c.value->>'athleteId' is not null
