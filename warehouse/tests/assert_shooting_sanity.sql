select event_id, player_id, fgm, fga, tpm, tpa, ftm, fta
from {{ ref('stg_player_games') }}
where fgm > fga or tpm > fgm or tpa > fga or ftm > fta
