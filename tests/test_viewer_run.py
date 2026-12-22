from datetime import date

import numpy as np
import pytest

from highland import viewer_run as R


def _c(season, median, end, share):
    return {"season": season, "median_date": median, "end": end, "share_le2_obs": share}


def test_median_date():
    assert R.median_date([date(2026, 1, 1), date(2026, 1, 9), date(2026, 1, 3)]) == date(2026, 1, 3)
    assert R.median_date([date(2026, 1, 1), date(2026, 1, 3)]) == date(2026, 1, 2)


def test_candidate_windows_are_complete_and_end_after_low_by():
    got = R.candidate_windows(date(2026, 6, 15), date(2026, 12, 22))
    assert got == [("SWM", 2026), ("SIM", 2026)]  # NEM 2027 is not complete


def test_choose_window_takes_the_lowest_thin_share_after_low_by():
    rows = [
        _c("FIM", "2026-04-01", "2026-04-30", 0.0),  # before low_by: not eligible
        _c("SWM", "2026-07-17", "2026-09-30", 0.0002),
        _c("SIM", "2026-10-30", "2026-11-30", 0.18),
    ]
    assert R.choose_window(rows, date(2026, 6, 15))["season"] == "SWM"
    rows[2]["share_le2_obs"] = 0.0002  # tie: the later window
    assert R.choose_window(rows, date(2026, 6, 15))["season"] == "SIM"
    with pytest.raises(RuntimeError):
        R.choose_window(rows[:1], date(2026, 6, 15))


def test_low_by_mix_and_weighted_date():
    dates = [date(2026, 5, 1), date(2026, 6, 15), date(2026, 8, 1)]
    valid = np.zeros((3, 2, 2), bool)
    valid[0, 0] = True  # 2 pixels on the first date
    valid[2] = True  # 4 pixels on the last
    patch = np.array([[True, True], [False, False]])
    inside = np.ones((2, 2), bool)
    got = R.low_by_mix(valid, dates, patch, inside, date(2026, 6, 15))
    assert got == {
        "median_obs_on_or_before": 1.0,
        "median_obs_after": 1.0,
        "aoi_weight_share_on_or_before": pytest.approx(2 / 6),
    }
    assert R.clear_weighted_median_date(valid, dates, inside) == date(2026, 8, 1)
