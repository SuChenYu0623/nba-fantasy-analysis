import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import replacement as rep
from analysis.categories import CATEGORIES
from analysis.moves import NoProjectionError
from tests.test_analysis_valuation import proj as synthetic_proj


def synthetic(n=300, noise=0.3, seed=1):
    """總分由高到低等距；每類週量 ＝ 總分 × 0.5 ＋ 雜訊，所以分數差越大、對本週勝率的影響越大。"""
    rng = np.random.default_rng(seed)
    totals = pd.Series(np.linspace(6, -6, n), index=[f"p{i:03d}" for i in range(n)])
    x = pd.DataFrame({c: totals.to_numpy() * 0.5 + rng.normal(0, noise, n) for c in CATEGORIES}, index=totals.index)
    return x, totals


def test_crossing_interpolates_between_bins():
    table = pd.DataFrame({"mean_abs_dscore": [0.15, 0.35, 0.6], "mean_abs_dw": [0.004, 0.008, 0.012]})
    assert rep.crossing(table) == pytest.approx(0.35 + (0.01 - 0.008) / (0.012 - 0.008) * (0.6 - 0.35))


def test_crossing_in_first_bin_starts_from_origin():
    table = pd.DataFrame({"mean_abs_dscore": [0.2, 0.4], "mean_abs_dw": [0.02, 0.03]})
    assert rep.crossing(table) == pytest.approx(0.1)


def test_crossing_uses_first_bin_reaching_target_when_not_monotonic():
    table = pd.DataFrame({"mean_abs_dscore": [0.1, 0.3, 0.5, 0.7], "mean_abs_dw": [0.005, 0.012, 0.009, 0.02]})
    assert rep.crossing(table) == pytest.approx(0.1 + (0.01 - 0.005) / (0.012 - 0.005) * 0.2)


def test_crossing_never_reached_raises():
    table = pd.DataFrame({"mean_abs_dscore": [0.1, 0.3], "mean_abs_dw": [0.002, 0.004]})
    with pytest.raises(ValueError, match="never reaches 1%"):
        rep.crossing(table)


def test_bin_table_groups_by_absolute_score_gap():
    samples = pd.DataFrame({"dscore": [0.05, -0.08, 0.15, 0.0, 2.5], "dw": [0.01, -0.03, 0.02, 0.5, 0.5]})
    table = rep.bin_table(samples)
    assert table["bin"].tolist() == ["0–0.1", "0.1–0.2"]
    assert table["n"].tolist() == [2, 1]
    np.testing.assert_allclose(table["mean_abs_dscore"], [0.065, 0.15])
    np.testing.assert_allclose(table["mean_abs_dw"], [0.02, 0.02])


def test_calibrate_finds_delta_on_synthetic_league():
    x, totals = synthetic()
    tau = np.ones(len(CATEGORIES))
    cal = rep.calibrate(x, totals, tau)
    assert cal.monotonic
    assert cal.samples >= cal.table["n"].sum() > 1000  # |Δ| > 2 的樣本不進分組
    below = cal.table[cal.table["mean_abs_dw"] < rep.REPLACEMENT_WIN_IMPACT]["mean_abs_dscore"].max()
    above = cal.table[cal.table["mean_abs_dw"] >= rep.REPLACEMENT_WIN_IMPACT]["mean_abs_dscore"].min()
    assert below < cal.delta <= above
    again = rep.calibrate(x, totals, tau)
    assert again.delta == cal.delta
    pd.testing.assert_frame_equal(again.table, cal.table)


def test_noisier_weeks_need_larger_gap():
    x, totals = synthetic()
    calm = rep.calibrate(x, totals, np.ones(len(CATEGORIES)))
    noisy = rep.calibrate(x, totals, np.full(len(CATEGORIES), 16.0))
    assert noisy.delta > calm.delta


def test_swap_samples_respect_rank_ranges():
    x, totals = synthetic()
    samples = rep.swap_samples(x, totals, np.ones(len(CATEGORIES)), np.random.default_rng(0), leagues=50)
    assert len(samples) > 0 and list(samples.columns) == ["dscore", "dw"]
    step = totals.iloc[0] - totals.iloc[1]
    # 總分等距：dscore ＝ (換出者名次 − 換入者名次) × step；換出者 100–200（兩隊從前 200 名抽），換入者 90–230
    assert samples["dscore"].min() >= (100 - 230) * step - 1e-9
    assert samples["dscore"].max() <= (200 - 90) * step + 1e-9


def test_band_ranks():
    band = rep.band_ranks(pd.Series([10.0, 7.0, 5.0, 4.5, 4.2, 3.0]), 0.5, spots=4)
    assert band == {"v_n": 4.5, "line": 5.0, "floor": 4.0, "above": 2, "band_last": 5}


MATCHUP = {"variance_scale": 2.0, "week_spread": 0.5, "report": "m.md"}


@pytest.fixture
def env(monkeypatch, tmp_path):
    params = tmp_path / "projections" / "params.json"
    params.parent.mkdir()
    params.write_text(json.dumps({"projection": {"decay": 0.7}, "valuation": {"method": "z"},
                                  "inseason": {"lambda": 0.25}, "matchup": MATCHUP}))
    proj = synthetic_proj(300)
    monkeypatch.setattr(rep, "load_projection", lambda c, s, m: (None, proj, pd.DataFrame(), "A 季前預測（2027 季）"))
    monkeypatch.setattr(rep.wh, "load_week_counts", lambda c: {2027: 25})
    monkeypatch.setattr(rep.wh, "load_player_weeks", lambda c: pd.DataFrame({"season": [2026]}))
    monkeypatch.setattr(rep, "weekly_variance", lambda w: dict.fromkeys(CATEGORIES, 1.0))
    seen = {}

    def fake_calibrate(x, totals, tau):
        seen.update(x=x, totals=totals, tau=tau)
        table = pd.DataFrame({"bin": ["0–0.1"], "n": [10], "mean_abs_dscore": [0.05], "mean_abs_dw": [0.02]})
        return rep.Calibration(0.5, table, False, 10)

    monkeypatch.setattr(rep, "calibrate", fake_calibrate)
    return params, tmp_path / "docs" / "backtests", seen


def test_run_writes_delta_and_report_keeping_other_blocks(env):
    params, report_dir, seen = env
    before = json.loads(params.read_text())
    cal, band, report = rep.run(None, 2027, params, report_dir, date(2026, 10, 5))
    after = json.loads(params.read_text())
    assert after == before | {"valuation": {"method": "z", "replacement_delta": 0.5}}
    assert report == report_dir / "2026-10-05-replacement-band.md"
    np.testing.assert_allclose(seen["tau"], np.full(len(CATEGORIES), 2.0 * 1.5))
    assert list(seen["x"].columns) == list(CATEGORIES)
    assert seen["totals"].is_monotonic_decreasing
    assert band == rep.band_ranks(seen["totals"], 0.5)
    text = report.read_text()
    for part in ("# 同級區間 δ 校準報告", "A 季前預測（2027 季）", "δ ＝ 0.5000", "沒有隨 |Δ| 遞增",
                 f"同級區間（$1）：第 {band['above'] + 1}–{band['band_last']} 名", "A 隊名次 100–200"):
        assert part in text


def test_run_uses_remaining_weeks_for_inseason_snapshot(env, monkeypatch):
    params, report_dir, _ = env
    proj = synthetic_proj(300)
    monkeypatch.setattr(rep, "load_projection", lambda c, s, m: (date(2026, 12, 1), proj, pd.DataFrame(), "B 季中快照 2026-12-01"))
    weeks = pd.DataFrame({"season": 2027, "week_num": range(1, 21),
                          "end_date": [date(2026, 10, 25) + timedelta(days=7 * w) for w in range(20)]})
    monkeypatch.setattr(rep.wh, "load_fantasy_weeks", lambda c: weeks)
    _, _, report = rep.run(None, 2027, params, report_dir, date(2026, 12, 1))
    expected = int((weeks["end_date"] >= date(2026, 12, 1)).sum())
    assert f"預測來源：B 季中快照 2026-12-01；估值方法：z；週數：{expected}" in report.read_text()


@pytest.mark.parametrize("raw, message", [
    ({"valuation": {"method": "z"}}, "backtest-matchup"),
    ({"valuation": {"method": "z"}, "matchup": {"variance_scale": 2.0}}, "backtest-matchup"),
])
def test_run_refuses_without_matchup_params(env, raw, message):
    params, report_dir, _ = env
    params.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match=message):
        rep.run(None, 2027, params, report_dir, date(2026, 10, 5))
    assert json.loads(params.read_text()) == raw
    assert not report_dir.exists()


def test_run_refuses_without_fantasy_weeks(env):
    params, report_dir, _ = env
    with pytest.raises(ValueError, match="season 2028 has no fantasy weeks"):
        rep.run(None, 2028, params, report_dir, date(2026, 10, 5))
    assert not report_dir.exists()


def test_run_refuses_without_projection(env, monkeypatch):
    params, report_dir, _ = env
    before = params.read_text()

    def missing(c, s, m):
        raise NoProjectionError("season 2027 沒有預測，請先執行 nba-analysis project --season 2027")

    monkeypatch.setattr(rep, "load_projection", missing)
    with pytest.raises(ValueError, match="nba-analysis project --season 2027"):
        rep.run(None, 2027, params, report_dir, date(2026, 10, 5))
    assert params.read_text() == before and not report_dir.exists()


def test_run_writes_nothing_when_no_crossing(env, monkeypatch):
    params, report_dir, _ = env
    before = params.read_text()

    def no_crossing(x, totals, tau):
        raise ValueError("mean |ΔW| never reaches 1%")

    monkeypatch.setattr(rep, "calibrate", no_crossing)
    with pytest.raises(ValueError, match="never reaches"):
        rep.run(None, 2027, params, report_dir, date(2026, 10, 5))
    assert params.read_text() == before and not report_dir.exists()
