# 0026 — Recovery measures after a detected drop

- **Status:** accepted by the owner on 2026-12-22
- **Date:** 2026-12-22
- **Task:** M1.6

## Context

ROADMAP M1.6 asks for a recovery slope over the 5 years after the drop. De Keersmaecker et al. 2022 (RSE 274:112991, Fig. 5 and section 2.2, read directly) define YrYr = (mean f(t_delta) - mean f(t_dist)) / (t_delta - t_dist) with t_delta starting 5 years after the disturbance, and find YrYr and R80p more reliable than RRI. Kennedy et al. 2010 was not read, so nothing is taken from it. Numbers from `outputs/M1.6/run_summary.json` (primary mask `early_forest` alone, ADR 0023; 1,164 detections).

## Decision

1. **`slope_ts`:** the Theil-Sen slope of annual NBR over years y, y+1 ... y+5 (y the drop year), NBR per year, positive = regrowth. Only years with n_obs >= 3 are used and at least 3 valid points are needed (the same median-based logic as the thin rule), else NaN. OLS is rejected because one cloudy year moves it.
2. **`yryr`:** (NBR(y+5) - NBR(y)) / 5 with single annual values, as in the paper's definition with t_dist = y and t_delta = y+5. NaN when year y+5 is missing or outside the series (so it is NaN for drop years 2022 to 2026).
3. **Truncation:** for drop years 2022 to 2024 the years available are used (5, 4 and 3 points) and `rec_truncated` is set with `n_rec` written. **Drop year 2025 has only 2 points (2025, 2026) and its slope is NaN, like 2026 (1 point)**; `rec_truncated` is set for 2022 to 2026.
4. **`second_drop_in_window`:** set if another eligible pair y+1 to y+5 has z >= k.
5. The slope is computed for every cell's event pair (the qualifying largest drop, else the unthresholded largest) so M1.7 can aggregate; the drop year itself is the first point. Because of the dating rule (ADR 0024) the drop-year value can still contain pre-event scenes, or be the lowest value of a decline that continues the next year.

## Consequences

- Of 1,164 detections, **1,041 have a slope** (123 are NaN: 64 drop-year-2025 and 59 drop-year-2026 cells); **391 (33.6 %) are truncated** (drop years 2022 to 2026); 773 have a YrYr value. Valid years in the window: 6 for 758 cells, 5 for 183, 4 for 15, 3 for 85, 2 for 64 and 1 for 59.
- Median slope 0.0676 NBR per year (10th to 90th percentile 0.015 to 0.141); 96.1 % of slopes are positive; median YrYr 0.0924 NBR per year. The detected drops have median drop_corr 0.50 NBR, so a typical cell regains about 13 % of its drop per year in the first years. This describes the composites, not canopy structure.
- **A fast positive slope after a strong negative NBR has several readings that these data cannot separate:** regrowth of a native or planted stand, recolonisation by an invasive such as *Alstonia macrophylla*, **fire (burn and regreen of grass or understorey, the leading but untested reading of the 2019 to 2021 events, ADR 0025)**, return of a seasonal signal, or crop and tea cycles. Module B and field points must separate them.
- `second_drop_in_window` is set for none of the 1,164 detections (k = 11.5 is high). `one_year_dip` is set for 45 (3.9 %).
- Not done: R80p and RRI (defined in the same paper; not requested by the roadmap).
