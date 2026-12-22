# 0031 — Viewer Sentinel-2 drape: window and stretch

- **Status:** proposed. The owner chose SWM 2026 on 2026-12-22. The coded rule ("median scene date after the last
  `low_by`") is the implementer's reading of the owner's amended rule and awaits the owner's confirmation at acceptance.
- **Date:** 2026-12-22
- **Task:** M1.8

## Context

The drape is display only (ADR 0013: median reflectance bands are never used for indices). The plan's first rule
(most recent complete non-thin window whose median scene date follows every kept patch's `low_by`) picked SIM 2026,
which shows cloud, haze and holes. The last `low_by` is 2026-06-15.

| window | acquisitions | median scene date | AOI share <= 2 clear obs | AOI share 0 obs | median obs | cost, peak RSS |
|---|---|---|---|---|---|---|
| SWM 2026 | 38 | 2026-07-17 | 0.02 % | 0.004 % | 15 | 179 s, 3.1 GB |
| SIM 2026 | 15 | 2026-10-30 | 17.57 % | 2.97 % | 4 | 70 s, 1.4 GB |
| FIM 2025 (on disk) | 14 | 2025-03-30 (before 06-15) | 15.4 % | 0.3 % | 4 | none |

(Acquisitions, dates, shares and median counts: `outputs/M1.8/window_candidates.csv`, also `window_table` in
`run_summary.json`; FIM 2025 is the M1.6 composite on disk, not a candidate. Costs: `drape.candidates` in
`run_summary.json`, per window in a fresh process, so they vary between runs.)

The median scene date is taken over all acquisitions, including those with no clear pixel. Weighted by clear AOI
observations it is 2026-07-22 for SWM 2026 (unweighted 2026-07-17), also after 06-15.

Licence and attribution source: https://ewds.climate.copernicus.eu/licences/ec-sentinel

## Decision

- Among complete windows (ending before 2026-12-22, a fixed `AS_OF` date so that a rerun gives the same answer) whose
  **median scene date** is after the last kept patch's `low_by`, take the lowest share of AOI pixels with 2 or fewer
  clear observations; ties go to the later window. `viewer_run.choose_window` applies it. Result: **SWM 2026**
  (May to September).
- The owner's wording was "windows starting after the last `low_by`". SWM 2026 starts on 2026-05-01, before 06-15, so
  that reading would leave only SIM 2026; the median-date condition (the plan's original one) is what gives the window
  the owner chose.
- Stretch: one range for red, green and blue, the 2nd and 98th percentiles pooled over AOI pixels with 3 or more clear
  observations: **0.0189 to 0.1348** reflectance. The 2/98 pair is a display convention.
- Lossless WebP with alpha, z10-14 (pixel 9.49 m at z14); transparent where there is no clear observation.

## Consequences

- One median spans **five months of vegetation change** (ADR 0011). A pixel may show a state that held on no single
  date, and openings in May or June can be diluted by the months around them.
- Every kept patch's `low_by` precedes the median date, not the window's start. For the two 2026 patches the median
  has a small part of the window from on or before `low_by` (`outputs/M1.8/lowby_mix.csv`):

| patch | `low_by` | median clear obs per pixel on or before / after | AOI share of clear observations on or before |
|---|---|---|---|
| 2026-r221c109 | 2026-05-30 | 2 / 16 | 10.4 % |
| 2026-r256c262 | 2026-06-15 | 2 / 14 | 18.5 % |

- A later kept patch or a later `AS_OF` changes the candidates; the rule then has to be rerun.
