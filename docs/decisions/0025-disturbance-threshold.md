# 0025 — Disturbance threshold: mirror-test false discovery rate

- **Status:** accepted by the owner on 2026-12-22
- **Date:** 2026-12-22
- **Task:** M1.6

## Context

The threshold must come from the data distribution (ROADMAP M1.6) and no NBR value may be typed in. Candidates: (a) an empirical mirror null; (b) a Gaussian per-cell false-alarm rate; (c) Otsu on the per-cell maximum z. Numbers are from `outputs/M1.6/threshold_curve.csv`, `threshold_curve_union.csv`, `threshold_curve_intersection.csv` and `run_summary.json`, on the primary mask `early_forest` alone (ADR 0023, 78,028 cells).

## Decision

1. **Method (a), mirror null, primary.** Over eligible (cell, pair) values in the primary mask, excluding era-boundary pairs (1,373,735 values), estimated FDR(k) = #(z <= -k) / #(z >= k), k a multiple of the per-pair noise scale (grid 1 to 25 in steps of 0.25). Rises are produced by the same noise (clouds, season, illumination) as drops, while openings produce drops. k is the smallest grid value with FDR <= q.
2. **q = 0.10 (owner decision).** On the primary-mask curve this gives **k = 11.5** (958 drops and 86 rises, FDR 0.0898). The NBR equivalent is k x sigma_pair = **0.314 to 0.538 NBR**, over the searchable non-boundary pairs only (drop years 2005 to 2026 without 2012, 2013, 2014 and 2022; sigma_pair 0.0273 to 0.0468). The union mask also gives k = 11.5 (1,044 detections) and the intersection k = 11.75 (1,028); the owner's 2026-12-21 note quoted 11.5 from the phase-1 union curve.
3. **A cell is detected** when it is in the primary mask and its largest eligible corrected drop (boundary pairs included, flagged) has z >= k. Result: **1,164 cells (104.76 ha, 1.49 % of mask cells)**; 958 from non-boundary pairs alone.
4. **Counts only for other q** (primary mask): q = 0.05 gives k = 12.75 and 752 cells (618 non-boundary); q = 0.20 gives k = 8.75 and 2,796 cells (2,406 non-boundary). The unthresholded layers are kept in `disturbance_layers.tif`, so q can be revisited.
5. **Comparison cuts:** the Gaussian rule k = Phi^-1(1 - alpha / 18 pairs) for alpha = 0.05, 0.10, 0.20 gives k = 2.77, 2.54, 2.29 (read at grid values 2.75, 2.5, 2.25), whose mirror FDR is 0.61, 0.65, 0.70 and which flag 39.0 %, 44.1 % and 50.0 % of mask cells. The z distribution is heavy-tailed (percentiles 1/10/50/90/99/99.9: -3.71, -1.39, 0.00, 1.53, 5.12, 10.32), so the Gaussian rule is unusable here. Otsu on the per-cell maximum z gives k = 4.60, read at **grid value 4.5** (not interpolated), mirror FDR 0.39 and 18.0 % of cells flagged. Neither is used.

## Uncertainty and limits of the estimate

- **Poisson noise on the rises.** 86 rises over 958 drops: FDR 0.090 +- 0.010 (one standard error, sqrt(86) / 958). The grid step matters as much: one step down (k = 11.25) gives FDR 0.102 (1,021 drops, above q), one step up (k = 11.75) gives 0.078 (883 drops). So q = 0.10 is met with a margin of about one standard error.
- **Not unconditionally conservative.** Rises that follow a real drop (recovery) count as false alarms, which inflates the estimate. But a drop whose **following pair is ineligible has no possible mirror**: drop year 2026 (no next pair) and drops followed by a thin year. The missing mirror makes the estimate anti-conservative for one-year-dip artefacts (a cloud or shadow dip that the next year would reverse) and is neutral for genuine events. 63 of the 1,164 detections have no eligible following pair.
- The mirror test cannot detect systematic artefacts that survive the per-pair offset, and cannot separate an opening from fire, pruning or construction.

## What the detector finds: severe events only

- Detected drops: drop_corr minimum **0.314**, median 0.504 (maximum 0.752); the median pre-drop NBR is 0.649. Median post-drop NBR is **0.136** (10th to 90th percentile -0.033 to 0.302); **17.4 %** of detections have a post-drop NBR below 0 and **40.7 %** below 0.1.
- At q = 0.10 this detector finds **severe, stand-replacing or burn-type events**. **Partial canopy opening or thinning is below detection**: such a change is expected to move NBR by less than the detection floor of 0.31 (not tested here), and the pair-to-pair noise is sigma 0.03 to 0.05 NBR. This limits what Module A can claim: it maps clearings and burns, not gradual or selective opening of a pine or turpentine stand. Mid-size drops are visible in `disturbance_layers.tif` (unthresholded) and at q = 0.20 (k = 8.75, NBR 0.239 to 0.409), at the price of an estimated FDR of 0.19.

## Validation without field data (descriptive; no accuracy figure; `run_summary.json`)

- **ALOS FNF 2017 to 2020:** of the 101 detections with drop years 2018 to 2020, 81 % were FNF forest in 2017 and 22 % (27 % of those forest cells) are FNF non-forest in 2020, against 7.9 % for undetected mask cells that were FNF forest in 2017. By drop year: 2018 has 3 of 6 forest cells lost, 2019 has 16 of 51, 2020 has 3 of 25.
- **Sentinel-2 FIM windows 2017 and 2025** (owner-approved; both ran). **Caveat on FIM 2017:** it has 3 items, a median of 1 clear observation per cell in the mask and only 5.6 % of mask cells with n_obs >= 3, so its NBR is a nearly single-scene value with undetected cloud edges possible.
  - For detections with drop years 2018 to 2024 (387 cells, 354 valid) the S2 NBR fell between the windows in 78.8 % of cells, against 39.5 % of undetected mask cells; AUC 0.79 (0.80 where both windows have n_obs >= 3, but that is only 10 detections).
  - **Effective N is the number of spatial clusters, not cells: 46 clusters** (8-connected), the largest a 149-cell patch in 2022 (then 27, 19, 17, 13 cells). At cluster level 67.4 % of clusters have a positive median S2 loss. By drop year, clusters with positive loss: 2022 5 of 5, 2024 15 of 16, 2023 1 of 3, 2018 2 of 3, 2019 4 of 7, 2020 3 of 6, 2021 1 of 6. The cell-level 99 % direction agreement for 2022 rests on one patch.
- **Drop years 2019, 2020, 2021, from the per-scene archive** (`late_events_2019_2021.csv`; 107 cells). These are not clear canopy opening and not obviously false detections.
  - Every one of them has two or more scenes below pre-drop NBR minus k sigma. The annual median NBR goes from about 0.65 to 0.23 (2019), 0.08 (2020) and 0.15 (2021) in the drop year.
  - **Recovery evidence first:** the annual medians are 0.40 (2020 group) and 0.47 (2021 group) one year after the drop and 0.66 and 0.55 two years after. For 2019 the lowest annual median (0.05) is the year after the dated year and it is at 0.38 two years after. (92 % and 100 % of the 2020 and 2021 cells are above the detection threshold again after one year, but that is a weak criterion.)
  - First low scenes: 2018-08-28 to 2019-05-11 (2019), 2019-07-30 to 2020-03-10 (2020) and 2020-10-04 to 2020-12-07 (2021); 6, 7 and 12 of them are first low in season-year y - 1 (dating rule, ADR 0024).
  - 41 of the 107 are grass in both WorldCover years (26 of 64, 15 of 25 and 0 of 18). **Interpretation, not a field result:** they are **not lasting canopy loss in most cells**, and burn-and-regreen is the leading reading. The groups differ: the 2021 group (0 of 18 grass-in-both; NBR 0.70, 0.19, -0.07, then about 0.48) is not grass, so **clearfell-and-burn cannot be excluded for 2021**; the 2019 group stays low (about -0.08 to 0.2) for around 18 months, which is not fast regreening.
  - The S2 comparison 2017 to 2025 shows a net NBR gain for these cells (positive-loss share 47 %, 16 % and 11 %) because they have recovered by 2025. S2 cannot tell recovery from a false detection here.
- **Stratified seeded sample of 60 detections** with annual and per-scene trajectories: `validation_sample.csv` and `validation_sample_scenes.csv`.

## Consequences

- No accuracy is claimed. An estimated FDR of about 9 % is a property of the symmetric-noise assumption, not a validated rate; M1.9 and M1.10 validate in the field.
- The curve is steep: FDR is 0.57 at k = 3, 0.35 at k = 5, 0.22 at k = 8, 0.14 at k = 10 and 0.041 at k = 13.
- Judge the 2020 and 2021 events and the 2022 patch against field knowledge before using them for restoration planning.
