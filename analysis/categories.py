"""11 類的共用定義（spec §1.3）。"""

CATEGORIES = ("fg_pct", "ft_pct", "tpm", "tp_pct", "pts", "reb", "ast", "stl", "blk", "tov", "dd")
PCT = {"fg_pct": ("fgm", "fga"), "ft_pct": ("ftm", "fta"), "tp_pct": ("tpm", "tpa")}
NEGATIVE = frozenset({"tov"})
STAT_COLUMNS = ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov", "dd")
