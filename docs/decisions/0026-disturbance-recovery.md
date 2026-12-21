# 0026 — Recovery measures after a detected drop

- **Status:** proposed
- **Date:** 2026-12-21
- **Task:** M1.6

## Context

ROADMAP M1.6 asks for a recovery slope over the 5 years after the drop. De Keersmaecker et al. 2022 (RSE 274:112991, Fig. 5 and section 2.2, read directly) define YrYr = (mean f(t_delta) - mean f(t_dist)) / (t_delta - t_dist) with t_delta starting 5 years after the disturbance, and find YrYr and R80p more reliable than RRI. Kennedy et al. 2010 was not read, so nothing is taken from it. Numbers from `run_summary.json`.

## Decision

1. **`slope_ts`:** the Theil-Sen slope of annual NBR over years y, y+1 ... y+5 (y the drop year), NBR per year, positive = regrowth. Only years with n_obs >= 3 are used and at least 3 valid points are needed (the same median-based logic as the thin rule), else NaN. OLS is rejected because one cloudy year moves it.
2. **`yryr`:** (NBR(y+5) - NBR(y)) / 5 with single annual values, as in the paper's definition with t_dist = y and t_delta = y+5. NaN when year y+5 is missing or outside the series (so it is NaN for drop years 2022 to 2026).
3. **Truncation:** for drop years 2022 to 2025 the years available are used and `rec_truncated` is set with `n_rec` written; 2026 has fewer than 3 points and gives NaN.
4. **`second_drop_in_window`:** set if another eligible pair y+1 to y+5 has z >= k.
5. The slope is computed for every cell's event pair (the qualifying largest drop, else the unthresholded largest) so M1.7 can aggregate; the drop year itself is the first point.

## Consequences

- Of 1,028 detections 911 have a slope; 374 (36.4 %) are truncated (drop years 2022 to 2026); 654 have a YrYr value. Valid years in the window: 6 for 649 cells, 5 for 165, 3 or 4 for 97, 1 or 2 for 117.
- Median slope 0.0715 NBR per year (10th to 90th percentile 0.018 to 0.142); 96.8 % of slopes are positive; median YrYr 0.0996 NBR per year. The detected drops themselves have median drop_corr 0.51 NBR, so a typical cell regains about 14 % of its drop per year in the first years, and the NBR is not back to its pre-drop value within 5 years for most. This describes the composites, not canopy structure.
- `second_drop_in_window` is set for none of the 1,028 detections (the threshold k = 11.75 is high). `one_year_dip` is set for 41 (4.0 %).
- A positive slope shows regrowth or return of a seasonal signal and does not separate alien invasive recolonisation (e.g. *Alstonia macrophylla*) from native regeneration; that needs Module B.
- Not done: R80p and RRI (defined in the same paper; not requested by the roadmap).
