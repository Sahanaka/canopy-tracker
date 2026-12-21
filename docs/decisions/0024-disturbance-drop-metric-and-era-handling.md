# 0024 — Year-on-year drop metric, offset correction and sensor-era handling

- **Status:** proposed
- **Date:** 2026-12-21
- **Task:** M1.6

## Context

M1.6 needs a per-cell largest year-on-year NBR drop on the annual `none` stack (ADR 0020, 0021). Season-years run December to November. The sensor eras (composite_summary.csv) give boundary drop years 2012 (L5+L7 to L7 SLC-off only), 2013 (to L7+L8), 2014 (to L8 only) and 2022 (to L8+L9). Numbers are from `outputs/M1.6/` (`year_pair_stats.csv`, `era_step_test.csv`, `run_summary.json`).

## Decision

1. **Pairs.** drop(y) = NBR(y-1) - NBR(y) for consecutive season-years, NaN if either year is NaN; no gap bridging (missing values are at most 0.29 % of cells). A pair is eligible when both years have n_obs >= 3 and the drop year is >= 2005 (ADR 0023). Eligible pairs per cell: 1,319,872 pair-cells in the 74,922 mask cells excluding the four boundary years.
2. **Offset and scale per pair.** drop_corr = drop minus the median of that pair over the primary mask; sigma_pair = 1.4826 x MAD over the same cells; z = drop_corr / sigma_pair. Over the mask, pair medians of the non-boundary years range from -0.030 to +0.036 NBR and sigma_pair from 0.027 to 0.049. "Largest" means the maximum of drop_corr over eligible pairs.
3. **Sensor eras.** Boundary pairs are flagged `era_boundary` (and 2012 also `slc_off_only_year`), corrected by the same per-pair offset, and excluded from setting k (ADR 0025). Test: each boundary pair median against the range of the non-boundary pair medians (2005 onward), with a block-bootstrap 95 % CI (1000 resamples, 11 x 11 cell blocks; 11 is the ceiling of the fitted spherical variogram range of 10.7 cells):

   | Drop year | Transition | Median drop | 95 % CI | Outside range |
   |---|---|---|---|---|
   | 2012 | L5+L7 to L7 SLC-off | +0.0071 | 0.0052 to 0.0090 | no |
   | 2013 | L7 SLC-off to L7+L8 | -0.0464 | -0.0485 to -0.0443 | **yes** |
   | 2014 | L7+L8 to L8 | +0.0118 | 0.0106 to 0.0132 | no |
   | 2022 | L8 to L8+L9 | -0.0099 | -0.0111 to -0.0088 | no |

   The reference range is -0.0303 to +0.0360. Only 2013 shows a step. Ordinary pair medians vary far more than the bootstrap CIs, which is why the test compares against the range, not zero. This is a per-pair AOI-wide relative normalisation of differences, not a reflectance harmonisation; it is consistent with `none` (ADR 0020), and it would also remove a real AOI-wide change in that pair.
4. **Season control.** For each detected cell the season-matched drop (median over the seasons present in both years of per-scene medians) and the SWM-only drop are computed from the per-scene archive, offset-corrected and scaled per pair the same way. `season_unconfirmed` is set when the season-matched z is below k. Of 1,028 detections, none lacks a shared season; 679 have season-matched z >= k, 348 are between 0 and k, 1 is at or below 0; 349 are flagged. SWM-only is unavailable for 104 detections and reaches z >= k for 244.
5. **Flags** (bit order in `outputs/M1.6/README.md`): era_boundary, slc_off_only_year, thin_neighbour (year after the drop has n_obs < 3), one_year_dip (the next pair is a rise with z <= -k, the mirror of the detection rule), season_unconfirmed, rec_truncated, second_drop_in_window, shadow_flag_either_year (shadow_share >= 0.5, ADR 0022), grass_both_wc.

## Consequences

- Year totals contain structure that is not necessarily openings: 2011 has 258 detections (25.1 %), 2022 has 160 (15.6 %) and 2005 and 2007 about 100 each (year_histogram.csv). 2011 is a season-shifted, thin year (ADR 0021: SWM layer empty for 74 % of cells); 99 of its 258 detections are season-unconfirmed. 2022 is an era boundary, but the S2 check agrees with its direction (ADR 0025 validation). Field points (M1.10) must decide.
- Era-boundary detections (192) are kept and flagged; the sensitivity without boundary drop years gives 836.
- Rejected: gap bridging; using the season-matched drop as primary (NaN where no season is shared); excluding boundary years outright.
