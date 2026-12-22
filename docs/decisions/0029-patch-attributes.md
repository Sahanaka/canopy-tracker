# 0029 — Patch attributes and tags

- **Status:** proposed
- **Date:** 2026-12-22
- **Task:** M1.7

## Context

The ROADMAP asks for year, magnitude, area, mean slope and terrain-shadow share. M1.6 also leaves flags and dating limits that a popup must not hide. The plan's D4, D5, D6 and D10 were approved on 2026-12-22. Numbers are from `outputs/M1.7/` (22 kept patches).

## Decision

1. **Attributes** are listed in `outputs/M1.7/README.md`. Year is given as the label and as the interval `year_from` to `year_to` (ADR 0024). `low_by` is an upper bound on reaching the post-drop level, not the onset.
2. **Season-unconfirmed cells are kept** and carried as `sh_season_unc` (ADR 0024: the flag misfires for mid-year events).
3. **No burn tag.** The data cannot separate burn-and-regreen from clearfell followed by grass or fern (ADR 0026). The regreen level pre_nbr - k x sigma_pair is -0.05 to 0.44 NBR over the detected cells (median 0.22), below the Sentinel-2 grass median of 0.42 (ADR 0017; a different sensor and window, so indicative only), so grass regrowth can also pass it. `sh_regreen_1y`/`2y`, `sh_dip`, `sh_grass_wc` and `sh_post_neg` are carried as measurements and described as "regreened", never "burned".
4. **No halfway-onset layer** (deferred; it would change the ADR 0024 dating method). Revisit when M1.10 records `opened_years_ago`.
5. **Slope:** `slope_mean` over all cells (the acceptance criterion) and `slope_core` over cells whose 8 neighbours are in the patch. The DEM is a surface model (ADR 0015), so clearing edges inflate slope; 10 of the 22 kept patches have no core cell and no `slope_core`.
6. **Terrain shadow:** `shadow_share` and `sh_shadow` are written. Both are 0 on every kept patch, so tables with and without the flag are identical (`patch_by_year.csv`). This reflects the sun and terrain geometry of these scenes, not an absence of illumination effects; `d_cos_i` (-0.027 to 0.057) is the informative term (ADR 0022).

## Consequences

- Across the kept patches: `drop_mean` 0.375 to 0.649 (median 0.495); `post_nbr` median 0.134; `slope_mean` 12.3 to 31.1 degrees (median 21.7); elevation 1,185 to 1,666 m.
- 7 of 22 patches have most cells season-unconfirmed; keeping confirmed cells only gives 13 patches and 43.65 ha.
- `sh_regreen_2y` has a median of 1.0 over the 18 patches where it exists: most patches are back above the threshold level two years on. What grew back is unknown.
- One kept patch (2019-r009c110) is 94 % grass in both WorldCover years, season-unconfirmed in all cells, and regreened by the second year. It is a candidate for a field check, not a confirmed loss of tree canopy.
- A patch touching the AOI edge (1 of 22) or the forest-mask edge has a lower-bound area.
