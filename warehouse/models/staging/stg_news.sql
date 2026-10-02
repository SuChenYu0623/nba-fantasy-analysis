select
    article->>'id' as article_id,
    (article->>'published')::timestamptz as published_at,
    article->>'headline' as headline,
    article->>'description' as description,
    article->>'type' as article_type
from {{ ref('stg_news_articles') }}
