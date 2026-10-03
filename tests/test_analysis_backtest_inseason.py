import json
from datetime import date, timedelta

import pandas as pd
import pytest

from analysis import backtest_inseason as bi
from analysis.inseason import InseasonParams
from analysis.projection import ProjectionParams
from tests.analysis_support import frame, game

OPEN = date(2025, 10, 21)
PARAMS = ProjectionParams(decay=0.5, shrink_target="league", minutes_basis="season", age_adjust=False)


def weeks(n=6):
    return pd.DataFrame([{"season": 2026, "week_num": w + 1, "start_date": OPEN + timedelta(days=7 * w),
                          "end_date": OPEN + timedelta(days=7 * w + 6)} for w in range(n)])


def test_checkpoints_skip_first_and_last_three_weeks():
    assert bi.checkpoints(weeks(6), 2026) == [OPEN + timedelta(days=7), OPEN + timedelta(days=14)]


def test_minutes_and_games_errors_by_hand():
    ros = frame([game("a", OPEN, 2026, minutes=30)] * 5 + [game("a", OPEN, 2026, minutes=40)] * 5
                + [game("b", OPEN, 2026, minutes=10)])
    proj = pd.DataFrame({"player_id": ["a", "b"], "minutes": [30.0, 10.0], "games": [8.0, 1.0]})
    assert bi.minutes_error(proj, ros) == pytest.approx(5.0)  # a：實際平均 35，b 不足 200 分鐘
    assert bi.remaining_games_error(proj, ros) == pytest.approx(2.0)


def _synthetic():
    rows = []
    for i in range(30):
        d = date(2024, 11, 1) + timedelta(days=i)
        for pid, mins, pts in (("a", 30, 20), ("b", 25, 12), ("c", 15, 6)):
            rows.append(game(pid, d, 2025, minutes=mins, pts=pts, fga=10, fgm=5, fta=4, ftm=3, tpa=3, tpm=1, reb=5, ast=3))
    for i in range(42):
        d = OPEN + timedelta(days=i)
        for pid, mins, pts in (("a", 32, 24), ("b", 20, 8), ("c", 18, 9)):
            rows.append(game(pid, d, 2026, minutes=mins, pts=pts, fga=11, fgm=5, fta=3, ftm=2, tpa=4, tpm=2, reb=6, ast=2))
    sched = pd.DataFrame([{"season": 2026, "game_date": OPEN + timedelta(days=i), "team_id": "1"} for i in range(42)])
    return frame(rows), sched


def test_folds_and_evaluate_run_on_synthetic_season():
    games, sched = _synthetic()
    folds = bi.build_folds(games, pd.DataFrame(columns=["player_id", "birth_date"]), {2026: OPEN}, weeks(), sched, PARAMS, (2026,))
    assert [f.as_of for f in folds] == bi.checkpoints(weeks(), 2026)
    result = bi.evaluate(folds, InseasonParams(0.5, 5.0, 10.0, 20.0))
    assert list(result.columns) == ["season", "as_of", "rates", "minutes", "games"]
    assert len(result) == 2 and result[["rates", "minutes", "games"]].notna().all().all()


def _fake_evaluate(passing: bool):
    def evaluate(folds, p: InseasonParams) -> pd.DataFrame:
        rates = abs(p.lam - 0.25) + 1 if passing else p.lam + 1
        minutes = abs(p.minutes_m0 - 5) + abs(p.minutes_half_life - 10) + 1
        games = abs(p.games_g0 - 20) + 1
        return pd.DataFrame([{"season": 2026, "as_of": OPEN, "rates": rates, "minutes": minutes, "games": games}])
    return evaluate


@pytest.mark.parametrize("passing", [True, False])
def test_run_backtest_writes_params_only_when_passing(monkeypatch, tmp_path, passing):
    params_path = tmp_path / "projections" / "params.json"
    params_path.parent.mkdir()
    params_path.write_text(json.dumps({"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season",
                                                      "age_adjust": False, "games_k": 41.0}, "valuation": {"method": "g"}}))
    for name in ("load_games", "load_bios", "load_fantasy_weeks", "load_schedule"):
        monkeypatch.setattr(bi.wh, name, lambda c: pd.DataFrame())
    monkeypatch.setattr(bi.wh, "load_openers", lambda c: {2026: OPEN})
    monkeypatch.setattr(bi, "build_folds", lambda *a, **k: [])
    monkeypatch.setattr(bi, "evaluate", _fake_evaluate(passing))
    block, passed, report = bi.run_backtest_inseason(None, tmp_path / "docs" / "backtests", params_path, date(2026, 10, 4), (2026,))
    assert passed is passing
    assert (block["lambda"], block["minutes_m0"], block["minutes_half_life"], block["games_g0"]) == ((0.25 if passing else 0.1), 5.0, 10.0, 20.0)
    assert report.exists() and "只用季前" in report.read_text()
    saved = json.loads(params_path.read_text())
    assert ("inseason" in saved) is passing
    assert saved["valuation"] == {"method": "g"}
