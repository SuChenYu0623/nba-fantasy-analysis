"""第 1 層：預測（spec §4）。每場預期 = 每分鐘效率 × 預期上場時間；整季 = 每場 × 預期出賽場數。"""
import itertools
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

RATE_STATS = ("fga", "fta", "tpa", "pts", "reb", "ast", "stl", "blk", "tov")
PCT_STATS = {"fg": ("fgm", "fga"), "ft": ("ftm", "fta"), "tp": ("tpm", "tpa")}
DD_CATS = ("pts", "reb", "ast", "stl", "blk")
OUTPUT_STATS = ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov")
PROJECTION_COLUMNS = ["player_id", "position", "minutes", "games", "adjusted", *OUTPUT_STATS, "dd_rate"]
PRIOR_COLUMNS = ["player_id", "key", "value", "strength"]
PRIOR_KEYS = (*(f"r_{c}" for c in RATE_STATS), *(f"p_{p}" for p in PCT_STATS), "dd")
TARGET_GROUPS = ("G", "F", "C", "league")
TARGET_PREFIX = "__target_"
SEASON_GAMES = 82
TRAIN_SEASONS = 2
ROTATION_MINUTES = 1000
AGE_PAIR_MINUTES = 500
K_MAX = 1e6

DECAYS = (0.3, 0.5, 0.7, 1.0)
SHRINK_TARGETS = ("position", "league")
MINUTES_BASES = ("season", "last20", "last40", "blend20")
GAMES_KS = (5.0, 10.0, 20.0, 41.0, 82.0)
AGE_BINS = ((None, 22, "<=22"), (23, 24, "23-24"), (25, 27, "25-27"), (28, 30, "28-30"), (31, 33, "31-33"), (34, None, ">=34"))
POSITION_GROUPS = {"PG": "G", "SG": "G", "G": "G", "SF": "F", "PF": "F", "F": "F", "C": "C"}


@dataclass(frozen=True)
class ProjectionParams:
    decay: float
    shrink_target: str
    minutes_basis: str
    age_adjust: bool
    games_k: float = 41.0


def projection_grid() -> list[ProjectionParams]:
    return [
        ProjectionParams(d, t, m, a)
        for d, t, m, a in itertools.product(DECAYS, SHRINK_TARGETS, MINUTES_BASES, (False, True))
    ]


def training_window(games: pd.DataFrame, target_season: int, as_of: date) -> pd.DataFrame:
    train = games[(games["season"] >= target_season - TRAIN_SEASONS) & (games["season"] < target_season)]
    if train.empty:
        raise ValueError(f"no training data for season {target_season}")
    if (pd.to_datetime(train["game_date"]) >= pd.Timestamp(as_of)).any():
        raise ValueError("training data must be strictly before as_of")
    return train


def time_weights(game_dates: pd.Series, as_of: date, decay: float) -> np.ndarray:
    days = (pd.Timestamp(as_of) - pd.to_datetime(game_dates)).dt.days.to_numpy(dtype=float)
    return decay ** (days / 365.0)


def position_group(position: str) -> str:
    token = position.split("-")[0] if position else ""
    return POSITION_GROUPS.get(token, "league")


def primary_positions(games: pd.DataFrame) -> pd.Series:
    known = games[games["position"] != ""]
    counts = known.groupby(["player_id", "position"]).size().reset_index(name="n")
    counts = counts.sort_values(["player_id", "n", "position"], ascending=[True, False, True])
    return counts.drop_duplicates("player_id").set_index("player_id")["position"]


def _observed(made, exposure, center) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
    made, exposure = np.asarray(made, dtype=float), np.asarray(exposure, dtype=float)
    mask = exposure > 0
    return made[mask], exposure[mask], None if center is None else np.asarray(center, dtype=float)[mask]


def _moments(s: np.ndarray, n: np.ndarray, center: np.ndarray | None) -> tuple[float, float, np.ndarray]:
    """回傳 (m̄, v, c)：m̄ 為曝光量加權的中心平均，v 為以 c 為中心的加權變異。center=None 時中心為全體平均。"""
    c = np.full(len(n), s.sum() / n.sum()) if center is None else center
    return float((n * c).sum() / n.sum()), float((n * (s / n - c) ** 2).sum() / n.sum()), c


def poisson_k(made, exposure, center=None) -> float:
    """Gamma-Poisson empirical Bayes 收縮強度（method of moments），單位同 exposure。center 為每位球員的收縮目標（預設全體平均）。"""
    s, n, center = _observed(made, exposure, center)
    if len(n) < 2:
        return K_MAX
    m, v, c = _moments(s, n, center)
    tau2 = v - c.sum() / n.sum()
    return K_MAX if tau2 <= 0 else min(m / tau2, K_MAX)


def binomial_k(made, attempts, center=None) -> float:
    """Beta-binomial empirical Bayes 收縮強度（method of moments），單位同 attempts。center 為每位球員的收縮目標（預設全體平均）。"""
    s, n, center = _observed(made, attempts, center)
    if len(n) < 2:
        return K_MAX
    m, v, c = _moments(s, n, center)
    tau2 = v - (c * (1 - c)).sum() / n.sum()
    return K_MAX if tau2 <= 0 else min(max(m * (1 - m) / tau2 - 1, 0.0), K_MAX)


def shrink(made, exposure, k: float, target) -> np.ndarray:
    made, exposure, target = (np.asarray(x, dtype=float) for x in (made, exposure, target))
    denom = exposure + k
    return np.divide(made + k * target, denom, out=target.copy(), where=denom > 0)


def group_targets(made, exposure, groups, mode: str) -> dict[str, float]:
    """各位置組的收縮目標（曝光量加權平均）；mode 為 league 時全部等於全體平均。"""
    made, exposure, groups = np.asarray(made, dtype=float), np.asarray(exposure, dtype=float), np.asarray(groups)
    league = made.sum() / exposure.sum() if exposure.sum() > 0 else 0.0
    out = dict.fromkeys(TARGET_GROUPS, league)
    if mode == "position":
        for group in TARGET_GROUPS[:-1]:
            mask = groups == group
            if exposure[mask].sum() > 0:
                out[group] = made[mask].sum() / exposure[mask].sum()
    elif mode != "league":
        raise ValueError(f"unknown shrink target {mode}")
    return out


def shrink_targets(made, exposure, groups, mode: str) -> np.ndarray:
    """每位球員所屬群組的收縮目標。"""
    targets = group_targets(made, exposure, groups, mode)
    return np.array([targets[g] for g in np.asarray(groups)], dtype=float)


def age_on(birth: date, season: int) -> int:
    ref = date(season, 2, 1)
    return ref.year - birth.year - ((ref.month, ref.day) < (birth.month, birth.day))


def age_bin(age: int) -> str:
    for lo, hi, label in AGE_BINS:
        if (lo is None or age >= lo) and (hi is None or age <= hi):
            return label
    raise ValueError(age)


def _season_rates(train: pd.DataFrame) -> pd.DataFrame:
    cols = list(RATE_STATS) + ["fgm", "ftm", "tpm", "minutes"]
    s = train.groupby(["player_id", "season"])[cols].sum()
    out = pd.DataFrame(index=s.index)
    out["minutes"] = s["minutes"]
    for c in RATE_STATS:
        out[f"r_{c}"] = s[c] / s["minutes"]
    for p, (mk, att) in PCT_STATS.items():
        out[f"p_{p}"] = (s[mk] / s[att]).where(s[att] > 0)
    return out.reset_index()


def age_curve(train: pd.DataFrame, bios: pd.DataFrame) -> dict[str, dict[str, float]]:
    """delta method：相鄰兩季（各 ≥ AGE_PAIR_MINUTES 分鐘）的效率變化，依前一季年齡分組加權平均。"""
    rates = _season_rates(train)
    rates = rates[rates["minutes"] >= AGE_PAIR_MINUTES]
    nxt = rates.assign(season=rates["season"] - 1)
    pairs = rates.merge(nxt, on=["player_id", "season"], suffixes=("_prev", "_next"))
    births = dict(zip(bios["player_id"], bios["birth_date"]))
    pairs = pairs[pairs["player_id"].isin(births)]
    if pairs.empty:
        return {}
    pairs["bin"] = [age_bin(age_on(births[p], s)) for p, s in zip(pairs["player_id"], pairs["season"])]
    pairs["w"] = 2 / (1 / pairs["minutes_prev"] + 1 / pairs["minutes_next"])
    cols = [c for c in rates.columns if c.startswith(("r_", "p_"))]
    curve: dict[str, dict[str, float]] = {}
    for label, grp in pairs.groupby("bin"):
        deltas = {}
        for c in cols:
            d = grp[f"{c}_next"] - grp[f"{c}_prev"]
            ok = d.notna()
            if ok.any():
                deltas[c] = float((d[ok] * grp.loc[ok, "w"]).sum() / grp.loc[ok, "w"].sum())
        curve[label] = deltas
    return curve


def _apply_age(rates: pd.DataFrame, curve: dict, bios: pd.DataFrame, target_season: int) -> pd.DataFrame:
    births = dict(zip(bios["player_id"], bios["birth_date"]))
    out = rates.copy()
    for pid in out.index:
        birth = births.get(pid)
        if birth is None or pd.isna(birth):
            continue
        for col, delta in curve.get(age_bin(age_on(birth, target_season - 1)), {}).items():
            out.loc[pid, col] += delta
    rate_cols = [c for c in out.columns if c.startswith("r_")]
    pct_cols = [c for c in out.columns if c.startswith("p_")]
    out[rate_cols] = out[rate_cols].clip(lower=0)
    out[pct_cols] = out[pct_cols].clip(lower=0, upper=1)
    return out


def base_minutes(train: pd.DataFrame, basis: str) -> pd.Series:
    t = train.sort_values(["player_id", "game_date"])
    last_season = t.groupby("player_id")["season"].transform("max")
    season_avg = t[t["season"] == last_season].groupby("player_id")["minutes"].mean()

    def tail(n: int) -> pd.Series:
        return t.groupby("player_id").tail(n).groupby("player_id")["minutes"].mean()

    if basis == "season":
        return season_avg
    if basis == "last20":
        return tail(20)
    if basis == "last40":
        return tail(40)
    if basis == "blend20":
        return 0.5 * season_avg + 0.5 * tail(20)
    raise ValueError(f"unknown minutes basis {basis}")


def projected_games(train: pd.DataFrame, target_season: int, decay: float, k: float) -> tuple[pd.Series, float]:
    ps = train.groupby(["player_id", "season"]).agg(gp=("event_id", "count"), minutes=("minutes", "sum")).reset_index()
    rotation = ps[ps["minutes"] >= ROTATION_MINUTES]
    base = rotation if len(rotation) else ps
    mu = base["gp"].sum() / (len(base) * SEASON_GAMES)
    w = decay ** (target_season - 1 - ps["season"])
    num = (w * ps["gp"]).groupby(ps["player_id"]).sum()
    den = (w * SEASON_GAMES).groupby(ps["player_id"]).sum()
    rate = (num + k * mu) / (den + k)
    return rate * SEASON_GAMES, float(mu)


def _effective_arrays(codes: np.ndarray, size: int, made: np.ndarray, exposure: np.ndarray, weights: np.ndarray):
    """時間加權有效樣本：x = Σw·made / Σw·e，n_eff = (Σw·e)² / Σ(w²·e)，回傳 (x·n_eff, n_eff)。權重同乘常數時結果不變。"""
    sw_made = np.bincount(codes, weights=weights * made, minlength=size)
    sw_e = np.bincount(codes, weights=weights * exposure, minlength=size)
    sw2_e = np.bincount(codes, weights=weights**2 * exposure, minlength=size)
    n_eff = np.divide(sw_e**2, sw2_e, out=np.zeros(size), where=sw2_e > 0)
    rate = np.divide(sw_made, sw_e, out=np.zeros(size), where=sw_e > 0)
    return rate * n_eff, n_eff


def _effective(train: pd.DataFrame, weights: np.ndarray, made_col: str, exposure_col: str, index: pd.Index) -> tuple[pd.Series, pd.Series]:
    codes = index.get_indexer(train["player_id"])
    made, n = _effective_arrays(codes, len(index), train[made_col].to_numpy(dtype=float), train[exposure_col].to_numpy(dtype=float), np.asarray(weights, dtype=float))
    return pd.Series(made, index=index), pd.Series(n, index=index)


def _pools(train: pd.DataFrame, weights: np.ndarray, index: pd.Index) -> dict[str, tuple[pd.Series, pd.Series]]:
    pools = {f"r_{c}": _effective(train, weights, c, "minutes", index) for c in RATE_STATS}
    pools |= {f"p_{p}": _effective(train, weights, mk, att, index) for p, (mk, att) in PCT_STATS.items()}
    return pools


def _dd_inputs(train: pd.DataFrame, weights: np.ndarray, minutes: pd.Series) -> tuple[pd.Series, pd.Series]:
    """每位球員一個固定縮放係數 = 預期分鐘 / 時間加權平均每場分鐘，保留場與場之間的分鐘起伏（雙十集中在高分鐘場次）。"""
    t = train.assign(w=weights)
    t = t[t["minutes"] > 0]
    avg_minutes = (t["w"] * t["minutes"]).groupby(t["player_id"]).sum() / t["w"].groupby(t["player_id"]).sum()
    factor = t["player_id"].map(minutes).fillna(0.0) / t["player_id"].map(avg_minutes)
    hits = sum((t[c] * factor >= 10).astype(int) for c in DD_CATS) >= 2
    codes = minutes.index.get_indexer(t["player_id"])
    made, n = _effective_arrays(codes, len(minutes), hits.to_numpy(dtype=float), np.ones(len(t)), t["w"].to_numpy(dtype=float))
    return pd.Series(made, index=minutes.index), pd.Series(n, index=minutes.index)


def shrinkage_strengths(train: pd.DataFrame, weights: np.ndarray, shrink_target: str = "league",
                        minutes_basis: str = "season") -> dict[str, float]:
    """各類別的收縮強度（報告用）。shrink_target 決定收縮中心；minutes_basis 決定雙十估計所用的上場分鐘。
    兩者與 project 的同名參數一致時，結果與 project 內部使用的估計相同（不含出場調整 adjustments）。"""
    index = pd.Index(sorted(train["player_id"].unique()), name="player_id")
    groups = primary_positions(train).reindex(index).fillna("").map(position_group).to_numpy()
    pools = _pools(train, weights, index)
    k = {}
    for key, (made, n) in pools.items():
        center = shrink_targets(made, n, groups, shrink_target)
        k[key] = poisson_k(made, n, center) if key.startswith("r_") else binomial_k(made, n, center)
    dd_made, dd_n = _dd_inputs(train, weights, base_minutes(train, minutes_basis).reindex(index).fillna(0.0))
    k["dd"] = binomial_k(dd_made, dd_n, shrink_targets(dd_made, dd_n, groups, shrink_target))
    return k


def _prior_frame(values: dict[str, pd.Series], strengths: dict[str, pd.Series],
                 targets: dict[str, tuple[dict[str, float], float]], minutes: pd.Series, games: pd.Series,
                 mu: float) -> pd.DataFrame:
    """季前預測的組成元件（B spec §3.2）：球員列＋各位置組的收縮目標列。"""
    target_ids = [TARGET_PREFIX + g for g in TARGET_GROUPS]
    parts = []
    for key in PRIOR_KEYS:
        v = values[key]
        parts.append(pd.DataFrame({"player_id": v.index, "key": key, "value": v.to_numpy(dtype=float),
                                   "strength": strengths[key].reindex(v.index).to_numpy(dtype=float)}))
        group_values, k = targets[key]
        parts.append(pd.DataFrame({"player_id": target_ids, "key": key,
                                   "value": [group_values[g] for g in TARGET_GROUPS], "strength": k}))
    parts.append(pd.DataFrame({"player_id": minutes.index, "key": "minutes", "value": minutes.to_numpy(dtype=float), "strength": np.nan}))
    parts.append(pd.DataFrame({"player_id": games.index, "key": "avail", "value": (games / SEASON_GAMES).to_numpy(dtype=float), "strength": np.nan}))
    parts.append(pd.DataFrame({"player_id": target_ids, "key": "avail", "value": mu, "strength": np.nan}))
    return pd.concat(parts, ignore_index=True)[PRIOR_COLUMNS]


def project_with_prior(games: pd.DataFrame, bios: pd.DataFrame, as_of: date, target_season: int,
                       params: ProjectionParams, adjustments: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """回傳 (預測, prior)。prior 供季中更新使用（B spec §3.2）。"""
    train = training_window(games, target_season, as_of)
    weights = time_weights(train["game_date"], as_of, params.decay)
    adj = (adjustments[adjustments["season"] == target_season] if adjustments is not None
           else pd.DataFrame(columns=["season", "player_id", "minutes", "games"]))
    index = pd.Index(sorted(set(train["player_id"]) | set(adj["player_id"])), name="player_id")
    positions = primary_positions(train).reindex(index).fillna("")
    groups = positions.map(position_group).to_numpy()

    rates = pd.DataFrame(index=index)
    strengths, targets = {}, {}
    for key, (made, n) in _pools(train, weights, index).items():
        target = shrink_targets(made, n, groups, params.shrink_target)
        k = poisson_k(made, n, target) if key.startswith("r_") else binomial_k(made, n, target)
        rates[key] = shrink(made, n, k, target)
        strengths[key] = n + k
        targets[key] = (group_targets(made, n, groups, params.shrink_target), k)
    if params.age_adjust:
        rates = _apply_age(rates, age_curve(train, bios), bios, target_season)

    minutes = base_minutes(train, params.minutes_basis).reindex(index).fillna(0.0)
    games_proj, mu = projected_games(train, target_season, params.decay, params.games_k)
    games_out = games_proj.reindex(index).fillna(mu * SEASON_GAMES)
    adjusted = pd.Series(False, index=index)
    for row in adj.itertuples(index=False):
        minutes[row.player_id] = float(row.minutes)
        if pd.notna(row.games):
            games_out[row.player_id] = float(row.games)
        adjusted[row.player_id] = True

    dd_made, dd_n = _dd_inputs(train, weights, minutes)
    dd_target = shrink_targets(dd_made, dd_n, groups, params.shrink_target)
    dd_k = binomial_k(dd_made, dd_n, dd_target)
    dd_rate = pd.Series(shrink(dd_made, dd_n, dd_k, dd_target), index=index)
    strengths["dd"] = dd_n + dd_k
    targets["dd"] = (group_targets(dd_made, dd_n, groups, params.shrink_target), dd_k)

    out = pd.DataFrame(index=index)
    out["position"] = positions
    out["minutes"] = minutes
    out["games"] = games_out
    out["adjusted"] = adjusted
    out["fga"] = rates["r_fga"] * minutes
    out["fgm"] = out["fga"] * rates["p_fg"]
    out["fta"] = rates["r_fta"] * minutes
    out["ftm"] = out["fta"] * rates["p_ft"]
    out["tpa"] = rates["r_tpa"] * minutes
    out["tpm"] = out["tpa"] * rates["p_tp"]
    for c in ("pts", "reb", "ast", "stl", "blk", "tov"):
        out[c] = rates[f"r_{c}"] * minutes
    out["dd_rate"] = dd_rate.where(minutes > 0, 0.0)

    values = {key: rates[key] for key in PRIOR_KEYS if key != "dd"} | {"dd": out["dd_rate"]}
    prior = _prior_frame(values, strengths, targets, minutes, games_out, mu)
    return out.reset_index()[PROJECTION_COLUMNS], prior


def project(games: pd.DataFrame, bios: pd.DataFrame, as_of: date, target_season: int,
            params: ProjectionParams, adjustments: pd.DataFrame | None = None) -> pd.DataFrame:
    return project_with_prior(games, bios, as_of, target_season, params, adjustments)[0]
