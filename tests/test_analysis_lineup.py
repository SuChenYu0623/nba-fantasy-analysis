from analysis import lineup as lu

ALL = "PG,SG,SF,PF,C"


def test_eligible_yahoo_and_espn_positions():
    assert lu.eligible("PG,SG") == {"PG", "SG", "G", "Util"}
    assert lu.eligible("PF,C") == {"PF", "F", "C", "Util"}
    assert lu.eligible("G") == {"PG", "SG", "G", "Util"}
    assert lu.eligible("G-F") == {"PG", "SG", "G", "SF", "PF", "F", "Util"}
    assert lu.eligible("") == {"Util"} and lu.eligible("XX") == {"Util"}


def test_assign_maximum_matching_prefers_specific_slots():
    elig = {"pg": lu.eligible("PG")} | {f"c{i}": lu.eligible("C") for i in range(5)}
    placed = lu.assign(list(elig), elig)
    assert len(placed) == 5  # 5 個 C 只放得下 4 個（C、C、Util、Util）
    assert placed["pg"] == "PG"
    assert sorted(s for p, s in placed.items() if p != "pg") == ["C", "C", "Util", "Util"]
    assert lu.assign([], elig) == {}


def test_assign_treats_unknown_player_as_util_only():
    assert lu.assign(["ghost"], {}) == {"ghost": "Util"}


def test_by_value_follows_rank_and_benches_who_cannot_fit():
    elig = {f"c{i}": lu.eligible("C") for i in range(5)}
    rank = {f"c{i}": 5 - i for i in range(5)}  # c4 排名最高、c0 最低
    assert set(lu.by_value(list(elig), rank, elig)) == {"c1", "c2", "c3", "c4"}


def test_by_value_ranks_players_without_rank_last():
    elig = {f"p{i}": lu.eligible(ALL) for i in range(11)}
    rank = {f"p{i}": i for i in range(1, 11)}  # p0 沒有排名
    assert "p0" not in lu.by_value(list(elig), rank, elig)


def test_by_value_reassigns_slots_to_fit_more_players():
    # 依序放入時 x 先占了 PG；最大匹配會把 x 移到 SG，讓 4 位只能打 PG 的球員都上場
    elig = {"x": lu.eligible("PG,SG")} | {p: lu.eligible("PG") for p in ("y", "z", "w", "v")}
    rank = {"x": 1, "y": 2, "z": 3, "w": 4, "v": 5}
    placed = lu.by_value(list(rank), rank, elig)
    assert set(placed) == set(rank) and placed["x"] == "SG"


def test_trim_removes_players_whose_removal_costs_least():
    elig = {f"p{i}": lu.eligible(ALL) for i in range(12)}
    value = {f"p{i}": float(i) for i in range(12)}
    sizes = []
    placed = lu.trim(list(elig), elig, lambda s: sizes.append(len(s)) or (sum(value[p] for p in s), 0.0))
    assert set(placed) == {f"p{i}" for i in range(2, 12)}
    assert sizes[0] == 11  # 每次評分的是移除一人後的名單


def test_trim_never_drops_a_player_needed_to_fill_slots():
    # c0 價值最低，但他是唯一能打 C 的人：移除他會讓可上場人數從 6 降到 5
    elig = {"c0": lu.eligible("C")} | {f"g{i}": lu.eligible("PG,SG") for i in range(10)}
    value = {"c0": 0.0} | {f"g{i}": float(i + 1) for i in range(10)}
    placed = lu.trim(list(elig), elig, lambda s: (sum(value[p] for p in s), 0.0))
    assert set(placed) == {"c0", "g5", "g6", "g7", "g8", "g9"}


def test_trim_without_excess_places_everyone():
    elig = {f"p{i}": lu.eligible(ALL) for i in range(3)}
    assert set(lu.trim(list(elig), elig, lambda s: (0.0, 0.0))) == set(elig)


def test_trim_compares_first_score_then_second():
    # 第一個分數（W）優先；W 相同時才看第二個分數（E）
    elig = {p: lu.eligible(ALL) for p in ("w", "e", *(f"p{i}" for i in range(9)))}
    first = {"w": 1.0, "e": 0.0} | {f"p{i}": 0.0 for i in range(9)}
    second = {"w": 0.0, "e": 5.0} | {f"p{i}": 1.0 for i in range(9)}
    placed = lu.trim(list(elig), elig, lambda s: (sum(first[p] for p in s), sum(second[p] for p in s)))
    assert "w" in placed and "e" in placed and len(placed) == 10
    tie = lu.trim(list(elig), elig, lambda s: (0.0, sum(second[p] for p in s)))
    assert "w" not in tie and "e" in tie
