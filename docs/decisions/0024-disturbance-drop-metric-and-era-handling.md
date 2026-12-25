# 0024 — Year-on-year drop metric, dating rule, offset correction and sensor-era handling

- **Status:** accepted by the owner on 2026-12-22
- **Date:** 2026-12-22
- **Task:** M1.6

## Context

M1.6 needs a per-cell largest year-on-year NBR drop on the annual `none` stack (ADR 0020, 0021). Season-years run December to November. The sensor eras (composite_summary.csv) give boundary drop years 2012 (L5+L7 to L7 SLC-off only), 2013 (to L7+L8), 2014 (to L8 only) and 2022 (to L8+L9). Numbers are from `outputs/M1.6/` (`year_pair_stats.csv`, `era_step_test.csv`, `first_low_by_year.csv`, `run_summary.json`); the mask is `early_forest` alone (ADR 0023).

## Decision

1. **Pairs.** drop(y) = NBR(y-1) - NBR(y) for consecutive season-years, NaN if either is NaN; no gap bridging (missing values are at most 0.29 % of cells). A pair is eligible when both years have n_obs >= 3 and the drop year is >= 2005 (ADR 0023). There are 1,373,735 eligible non-boundary cell-pairs in the 78,028 mask cells.
2. **Offset and scale per pair.** drop_corr = drop minus the median of that pair over the primary mask; sigma_pair = 1.4826 x MAD over the same cells; z = drop_corr / sigma_pair. "Largest" is the maximum of drop_corr over eligible pairs. Over the **searchable non-boundary pairs** (drop years 2005 to 2026 without 2012, 2013, 2014 and 2022; 18 pairs), pair medians range from -0.0306 to +0.0365 NBR and sigma_pair from 0.0273 to 0.0468 (`final.sigma_by_pair_min_max`).
3. **Dating rule: a drop year is the season-year y with a +-1 season-year uncertainty.** The annual value is a median over the clear scenes of a season-year (Dec to Nov). An event that happens after the middle of the season-year's valid scenes leaves that year's median unchanged, and the drop is dated to season-year **y + 1** of the event. An event early in a season-year is dated to that year. A detection labelled y therefore means "the event happened between about the middle of season-year y - 1 and the end of season-year y". Gaps (cloudy seasons with few valid scenes) widen this. **M1.7 patches and the M1.8 time slider must carry this +-1 rule**, and must not present the year as an exact date.
4. **First low observation (dating layer).** For each detected cell: the date of the first valid scene in the window [start of season-year y - 1, end of season-year y] whose NBR is below `pre_nbr - k x sigma_pair`, where `pre_nbr` is the annual median of season-year y - 1, k is the ADR 0025 value and sigma_pair that of the drop pair (no new threshold). Bands `first_low_days_since_2000`, `first_low_season_year` and `n_low_scenes` in `disturbance_layers.tif`; `first_low_by_year.csv`.
   - **What it bounds.** It is an upper bound on the date the cell **reached about the post-drop level** (a fall of k x sigma, 0.31 to 0.54 NBR), **not the onset**. In 2011 that is roughly 4 to 6 months after the onset (below).
   - **The label is never earlier than the event.** The error runs one way: an event is never dated before it happened. In practice the +-1 rule means the event was in season-year y - 1 or y.
   - **Split.** Of 1,163 detections with a first low scene (1 has none), 369 (31.7 %) are first low in season-year y - 1 and 794 (68.3 %) in y. **31.7 % is a lower bound on the share of events that began in y - 1**; "68.3 % in y" must not be read as "most events happened in the labelled year", because the severe threshold is reached late. As a **sensitivity, not a method** (no band, no new threshold adopted): with a halfway rule (first scene below pre - 0.5 x drop_corr) 719 of the 1,164 detections (61.8 %) are first low in y - 1. A halfway onset layer is an open question for the owner.
   - By drop year the split varies widely (2008: 86 of 88 in y - 1; 2022: 81 of 168; 2014, 2016, 2018: none).
   - **2011 (263 detections, 13 clusters).** Median NBR of the valid cells in each of the four large clusters, on the dates that matter (valid cells in brackets for the 93-cell and 90-cell clusters; `-` = fewer than half of the cells valid):

     | Cluster (cells) | 2010-03-07 | 2010-07-21 | 2010-08-06 | 2010-10-01 | 2011-01-21 |
     |---|---|---|---|---|---|
     | 93 | 0.70 | 0.41 | 0.31 | 0.16 (82) | -0.05 |
     | 90 | 0.69 | 0.26 | 0.19 | 0.11 (68) | -0.07 |
     | 35 | 0.67 | 0.23 | 0.16 | - | -0.13 (7 valid) |
     | 32 | 0.69 | 0.34 | 0.29 | 0.24 (7 valid) | -0.06 |

     So onset for most 2011 detections falls **between 2010-03-07 and 2010-07-21, which is season-year 2010**, and NBR is near 0 by January 2011. A valid 2010-10-01 scene exists for 159 of the 263 cells. The first low scenes (2010-07-21 to 2011-03-10, median 2011-01-21; 47 cells first low in 2010) are the dates the cells reached the low level, 4 to 6 months after onset. (An earlier draft of this ADR said NBR stayed near 0.69 until 2010-08-06 with no valid scene before 2011-01-21; that came from three cells with sparse valid scenes and was wrong.) The label 2011 is the year after the event, as the dating rule says.
5. **Sensor eras.** Boundary pairs are flagged `era_boundary` (and the pairs with a SLC-off-only year on either side, drop years **2012 and 2013**, also `slc_off_only_year`), corrected by the same per-pair offset, and excluded from setting k (ADR 0025). Test: each boundary pair median against the range of the non-boundary pair medians (2005 onward), with a block-bootstrap 95 % CI (1000 resamples, 12 x 12 cell blocks; 12 is the ceiling of the fitted spherical variogram range of 11.7 cells; nugget 0.58, partial sill 1.72, on the standardised drops):

   | Drop year | Transition | Median drop | 95 % CI | Outside range |
   |---|---|---|---|---|
   | 2012 | L5+L7 to L7 SLC-off | +0.0076 | 0.0056 to 0.0095 | no |
   | 2013 | L7 SLC-off to L7+L8 | -0.0473 | -0.0492 to -0.0453 | **yes** |
   | 2014 | L7+L8 to L8 | +0.0124 | 0.0110 to 0.0137 | no |
   | 2022 | L8 to L8+L9 | -0.0099 | -0.0109 to -0.0087 | no |

   The reference range is -0.0306 to +0.0365. Only 2013 shows a step. Ordinary pair medians vary far more than the bootstrap CIs, so the test compares against the range, not zero. This is a per-pair AOI-wide relative normalisation of differences, not a reflectance harmonisation; it is consistent with `none` (ADR 0020), and it would also remove a real AOI-wide change in that pair.
6. **Season control and its limit.** For each detected cell the season-matched drop (median over the seasons present in both years of per-scene medians) and the SWM-only drop are computed from the per-scene archive, offset-corrected and scaled per pair. `season_unconfirmed` is set when the season-matched z is below k. **It misfires for mid-year events**: the season-matched drop compares seasons of y - 1 and y, and an event inside season-year y - 1 or between the compared scenes makes both years look similar in the shared seasons. The 100 unconfirmed 2011 detections (of 263) fit this: the per-cluster sequence in Decision 4 puts the onset of the large clusters in season-year y - 1, so the season-matched drop (y - 1 against y) is partly reduced. I did not test each cell. The flag must not be read as "probably false". Of 1,164 detections, none lacks a shared season; 758 have season-matched z >= k, 405 are between 0 and k, 1 is at or below 0; 406 (34.9 %) are flagged. SWM-only is unavailable for 109 and reaches z >= k for 283.
7. **Flags** (bit order in `outputs/M1.6/README.md`): era_boundary, slc_off_only_year, thin_neighbour (year after the drop has n_obs < 3), one_year_dip (the next pair is a rise with z <= -k, the mirror of the detection rule), season_unconfirmed, rec_truncated, second_drop_in_window, shadow_flag_either_year (shadow_share >= 0.5, ADR 0022), grass_both_wc.

## Consequences

- **Year totals contain real events and lag.** The 2011 detections (263, 22.6 % of all) are real events, not an artefact of a thin season-year: they form 13 spatial clusters (93, 90, 35 and 32 cells, and nine small ones with 13 cells in total), the cluster sequence in Decision 4 shows the decline starting in season-year 2010, and the dating rule above explains why they are labelled 2011. (An earlier draft of this ADR attributed them to the thin, season-shifted 2011 composite; that was wrong.) 2022 (168 cells, 14.4 %) has one 149-cell cluster; 2005, 2007 and 2008 carry about 100 each. Era-boundary detections (206) are kept and flagged; the sensitivity without boundary drop years gives 958.
- Events dated 2019, 2020 and 2021 are described in ADR 0025 (Validation) from the per-scene archive.
- **Upstream caveat (M1.5, not changed here):** the maximum annual NBR in the AOI over all years is 1.0218, above the physical limit of 1 (ADR 0019 edge and cirrus issues). It does not touch the detections, whose pre-drop NBR is about 0.65.
- Rejected: gap bridging; using the season-matched drop as primary (NaN where no season is shared); excluding boundary years outright.
