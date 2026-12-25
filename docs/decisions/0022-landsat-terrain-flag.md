# 0022 — Terrain-illumination flag on the Landsat 30 m grid

- **Status:** accepted by the owner on 2026-12-21 (recommendation D8 of docs/plans/M1.5.md)
- **Date:** 2026-12-20
- **Task:** M1.5

## Context

CLAUDE.md requires a terrain-shadow flag per scene, aggregated per composite, with results reported with and without it. ADR 0016 built that for Sentinel-2 on the 30 m grid nested in the 10 m grid and found the flag almost empty for the roughly 10:30 Sentinel-2 overpass (sun elevation 52.4 to 69.5 degrees),
warning that Landsat 5/7 winter sun (elevations in the 40s) needs a wider buffer and that the statement "the flag is almost empty" must not be carried over. The Landsat grid of ADR 0017 (335 x 334, corner 489165 / 758085) is 15 m off the S2 grid, so the M1.3 layers cannot be reused without smearing slopes.
Numbers are from `outputs/M1.5/`: `run_summary_cold.json`, `sun_angle_check.csv`, `scenes_used.csv`, the `ls_<sy>_shadow.tif` layers.

## Decision

1. **DEM on the Landsat grid.** Copernicus GLO-30 (items `Copernicus_DSM_COG_10_N06_00_E080_00_DEM` and `..._E081_00_DEM`) is loaded bilinearly onto the Landsat grid padded by a buffer (`terrain.nested_geobox(grid, 1, buffer_m)`). It is a DSM (ADR 0015), so the flag mixes terrain and canopy.
2. **Buffer from the data.** `horizon_buffer_m(z_min, elev_min, 2527 m)` with z_min = 1013.73 m (the minimum of the DEM over the Landsat grid; the whole grid is used, which is at least as low as the AOI polygon's minimum) and elev_min = **46.789 degrees**, the lowest sun elevation of the 662 acquisitions (LT05 2003-12-25, azimuth 136.07): 1421.6 m needed, **49 cells = 1470 m** loaded (one cell of margin).
   The ADR 0016 guard raises if any scene needs more; none did. The 40 cells of M1.3 (1200 m) would have been too narrow.
3. **Sun angles.** The scene-centre `view:sun_azimuth` and `view:sun_elevation` of each acquisition are compared with the NOAA solar position (`terrain.solar_position`, unit-tested against NREL SPA reference values) at the AOI centre and the scene time. They are kept when the slope-equivalent difference max(|d elevation|, |d azimuth| x sin zenith) is below ADR 0016's 1.01 degrees, otherwise the computed AOI-centre angles are used.
4. **Flag and aggregation as ADR 0016.** Per scene: self-shadow (cos i <= 0, Horn normals) union cast shadow (horizon-angle ray march); per year over the valid observations: `shadow_share`, `n_shadow`, `cos_i_mean`, `cos_i_min` (`ls_<sy>_shadow.tif`, 30 m, same grid as the composites). **The composite flag is shadow_share >= 0.5** (logic, not a tuned value: the median then takes or averages in a shadowed value). No low-illumination cut on cos i.

## Results

- **Sun-angle check (all 662 acquisitions):** the STAC values differ from the NOAA position at the AOI centre by a slope-equivalent of at most 0.647 degrees (median 0.436), azimuth -0.125 to +1.047 and elevation -0.647 to +0.027 degrees; **no acquisition exceeded 1.01**, so every scene uses its STAC angles. Sun elevation used: Landsat 5 46.79-63.42, Landsat 7 48.14-63.98, Landsat 8 50.01-65.15, Landsat 9 50.06-65.13 degrees; by season the mean is 61.2 (FIM), 61.4 (SWM), 59.0 (SIM) and 51.4 (NEM).
- **The flag is still nearly empty, but not empty.** Self-shadow occurs in 37 of 662 scenes (largest share of the AOI 1.08e-4, 12 cells), cast shadow in 113 (largest 3.43e-4, 38 cells), both at the lowest sun (LT05 2003-12-25). Any shadow occurs in 103 of 163 NEM scenes, 8 of 268 SWM, 2 of 114 SIM and none of 117 FIM scenes;
  all 38 scenes with sun elevation below 50 degrees have some (largest share 3.70e-4). The largest share of valid observations that were shadowed in one scene is 5.5e-4.
- **Per season-year:** `shadow_share >= 0.5` flags cells only in 2000 (6 cells), 2003 (2) and 2008 (2): 9 distinct cells in 27 years (at most 5.4e-5 of the AOI in a year). Cells with a negative minimum cos i (a valid observation of a self-shadowed facet) occur in 2000, 2003, 2004 (7 cells, minimum -0.040), 2006, 2007, 2008, 2009 (8 cells) and 2012.
  `cos_i_mean` over the AOI: yearly median 0.775 (2003) to 0.852 (2020), median of the 27 yearly medians 0.831; yearly p01 0.391 (2003) to 0.510.
- **With and without the flag** (variant `none`, AOI median NBR of the annual composite, all pixels against pixels without the flag): the largest change in any year is 1.8e-6 (flagged cells dropped) and 1.5e-5 (cells with any shadowed observation dropped). The binary flag does not move the AOI medians here; the continuous `cos_i_mean` is the illumination layer that carries information (as in ADR 0016).
- **Baseline** (2000-2003): median cos i 0.805, p01 0.444, no cell flagged.

## Consequences

- M1.6 reports each result for all pixels and for unflagged pixels, carries `cos_i_mean` for a sensitivity test, and records the `cos_i_mean` difference between the two compared composites next to every change. Expect an identical result for the binary flag in this AOI; do not describe it as removing shaded hillsides.
- Landsat 5/7 winter scenes (NEM, sun elevation 46.8 to 55 degrees) are the least lit: a year's median NBR mixes illumination as well as phenology and sensor (ADR 0021).
- The DSM, the 30 m blockiness and the up-to-one-cell registration uncertainty of ADR 0016 apply unchanged. Revisit with a DTM, a steeper AOI, or if `cos_i_mean` explains disturbance-signal variance in M1.6.
