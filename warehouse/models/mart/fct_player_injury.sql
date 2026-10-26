-- 每個美東日期、每位球員一列的 ESPN 傷況快照（保留所有歷史日期）。
select
    snapshot_date,
    player_id,
    fantasy_status,
    return_date,
    short_comment
from {{ ref('stg_injuries') }}
