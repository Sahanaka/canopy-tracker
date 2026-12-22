# 0029 — Patch attributes and tags

- **Status:** accepted by the owner on 2026-12-22
- **Date:** 2026-12-22
- **Task:** M1.7

## Context

The ROADMAP asks for year, magnitude, area, mean slope and terrain-shadow share. M1.6 also leaves flags and dating limits that a popup must not hide. The plan's D4, D5, D6 and D10 were approved on 2026-12-22. Numbers are from `outputs/M1.7/` (22 kept patches).

## Decision

1. **Attributes** are listed in `outputs/M1.7/README.md`. Year is given as the label and as the interval `year_from` to `year_to` (ADR 0024). `low_by` is the first date any cell was seen below the post-drop level (a single scene, so sensitive to one missed cloud or shadow); `low_med` is the median over cells of each cell's first such date. Neither is the onset.
2. **Season-unconfirmed cells are kept** and carried as `sh_season_unc` (ADR 0024: the flag misfires for mid-year events).
3. **No burn tag.** The data cannot separate burn-and-regreen from clearfell followed by grass or fern (ADR 0026). The detection level pre_nbr - k x sigma_pair has min / median / max -0.05 / 0.22 / 0.44 NBR over the 1,164 detected cells and -0.05 / 0.20 / 0.44 over the 793 kept cells (`run_summary.json`, `patches.detection_level_nbr`): median 0.22, below the S2 grass median of 0.42 (ADR 0017; a different sensor and window, so indicative only) for 98.7 % of detected cells (98.6 % of kept cells). `sh_above_lvl_1y`/`2y` are therefore described as "back above the detection level (as low as -0.05 NBR; not evidence of vegetation)". They are carried with `sh_dip`, `sh_grass_wc` and `sh_post_neg` as measurements; nothing is called burned.
4. **No halfway-onset layer** (deferred; it would change the ADR 0024 dating method). Revisit when M1.10 records `opened_years_ago`.
5. **Slope:** `slope_mean` over all cells (the acceptance criterion) and `slope_core` over cells whose 8 neighbours are in the patch. The DEM is a surface model (ADR 0015), so clearing edges can inflate slope: over the kept patches edge cells average 20.7 and core cells 19.2 degrees, and per patch `slope_mean - slope_core` runs -4.1 to 7.6 degrees (median 1.5; `run_summary.json`, `patches.slope_deg`). 10 of the 22 kept patches have no core cell and no `slope_core`.
6. **Terrain shadow:** `shadow_share` and `sh_shadow` are written. Both are 0 on every kept patch, so tables with and without the flag are identical (`patch_by_year.csv`). **The comparison has no power here:** the Landsat flag hardly ever fires in this AOI (9 cells in 27 years, ADR 0022) and on no detected cell (the 2000 and 2003 cells fall in season-years with no searchable drop). It does not show an absence of illumination effects; `d_cos_i` (-0.027 to 0.057) is the informative term (ADR 0022).

7. **Edge tags.** `at_aoi_edge` and `at_mask_edge`: a patch cell touches (8 neighbours) a cell outside the AOI or outside the start-of-period forest mask.

## Consequences

- Across the kept patches: `drop_mean` 0.375 to 0.649 (median 0.495); `post_nbr` median 0.134; `slope_mean` 12.3 to 31.1 degrees (median 21.7); elevation 1,185 to 1,666 m.
- 7 of 22 patches have most cells season-unconfirmed; keeping confirmed cells only gives 13 patches and 43.65 ha.
- `sh_above_lvl_2y` has a median of 1.0 over the 18 patches where it exists. That says NBR is back above a low level, not that anything particular grew back.
- **A drop that lasts one year can be tea pruning or another short cycle, not a lost tree stand.** For example `2024-r243c313` (13 cells, 6 flagged one-year dip; median NBR 0.67, 0.28, 0.65 in 2023 to 2025, `patch_trajectories.csv`). These data cannot separate the readings.
- A patch touching the AOI edge (1 of 22) or the forest-mask edge (16 of 22) may continue beyond it, so its area is a lower bound.

## Weakly supported patches (valid for the 13-cell floor)

Kept under the size rule, to be checked before anyone relies on them (counts are cells; median annual NBR and observation counts from `outputs/M1.7/patch_trajectories.csv`):

| patch | cells | flags |
|---|---|---|
| `2019-r009c110` | 17 | 16 of 17 cells majority grass in both WorldCover years; 17 of 17 season-unconfirmed; median NBR 0.69 (2018), 0.27 (2019), 0.02 (2020), 0.45 (2021) |
| `2026-r256c262` | 15 | 12 of 15 cells grass in both years; 14 of 15 season-unconfirmed; drop year is the last year, so no following pair and no mirror |
| `2005-r327c126` | 23 | 15 of 23 cells one-year dip; 23 of 23 season-unconfirmed; 2005 composite median 4 observations (minimum 3); touches the AOI edge |
