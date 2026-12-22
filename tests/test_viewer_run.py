from datetime import date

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
