select season, week_num, start_date, end_date
from {{ ref('fantasy_weeks') }}
