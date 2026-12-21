# 0025 — Disturbance threshold: mirror-test false discovery rate

- **Status:** proposed
- **Date:** 2026-12-21
- **Task:** M1.6

## Context

The threshold must come from the data distribution (ROADMAP M1.6) and no NBR value may be typed in. Candidates: (a) an empirical mirror null; (b) a Gaussian per-cell false-alarm rate; (c) Otsu on the per-cell maximum z. Numbers are from `outputs/M1.6/threshold_curve.csv`, `threshold_curve_union.csv` and `run_summary.json`.

## Decision

1. **Method (a), mirror null, primary.** Over eligible (cell, pair) values in the primary mask, excluding era-boundary pairs (1,319,872 values), estimated FDR(k) = #(z <= -k) / #(z >= k), k a multiple of the per-pair noise scale (grid 1 to 25 in steps of 0.25). Rises are produced by the same noise (clouds, season, illumination) as drops, while openings produce drops; slow recovery adds rises, so the estimate is conservative. k is the smallest grid value with FDR <= q.
2. **q = 0.10 (owner decision).** On the primary-mask curve this gives **k = 11.75** (836 drops and 75 rises, FDR 0.0897). The owner's decision text quoted k = 11.5, which is the value on the phase-1 **union**-mask curve (863 drops, 79 rises, FDR 0.0915). The final run recomputes the curve on the primary mask, as the plan says, so k differs by one grid step; the union value is `union_mask_q0.10` in `sensitivity.csv` (k = 11.5, 1,044 detections). The NBR equivalent is k x sigma_pair = 0.317 to 0.599 NBR for the non-boundary pairs.
3. **A cell is detected** when it is in the primary mask and its largest eligible corrected drop (boundary pairs included, flagged) has z >= k. Result: **1,028 cells (92.52 ha, 1.37 % of mask cells)**; 836 from non-boundary pairs alone.
4. **Counts only for other q** (primary mask): q = 0.05 gives k = 13.0 and 671 cells (541 non-boundary); q = 0.20 gives k = 9.0 and 2,418 cells (2,055 non-boundary). The unthresholded layers are kept in `disturbance_layers.tif`, so q can be revisited.
5. **Comparison cuts** (phase 1 was on the union mask; on the primary mask): the Gaussian rule k = Phi^-1(1 - alpha / 18 pairs) for alpha = 0.05, 0.10, 0.20 gives k = 2.77, 2.54, 2.29, whose mirror FDR is 0.61, 0.66, 0.70 and which flag 38.4 %, 43.6 % and 49.6 % of mask cells. The z distribution is heavy-tailed (percentiles 1/50/99/99.9: -3.71, 0.00, 5.08, 10.22), so the Gaussian rule is unusable here. Otsu on the per-cell maximum z gives k = 4.62 with mirror FDR 0.40 and 17.6 % of cells flagged. Neither is used.

## Consequences

- No accuracy is claimed. An estimated FDR of about 9 % is a property of the symmetric-noise assumption, not a validated rate; M1.9 and M1.10 validate in the field.
- The curve is steep: FDR is 0.57 at k = 3, 0.37 at k = 5, 0.16 at k = 10 and 0.048 at k = 13. A moderate drop (the median detection has drop_corr 0.51; the smallest 0.34) is required.
- The mirror test treats rises that follow a real drop as false alarms and cannot detect drops that are systematic (e.g. a pair-wide artefact that survives the per-pair offset). It cannot separate a real opening from fire, pruning or construction.
- Validation without field data (descriptive, no accuracy figure; `run_summary.json`):
  - ALOS FNF 2017 to 2020: of the 45 detections with drop years 2018 to 2020, 87 % were FNF forest in 2017 and 22 % (26 % of those) are FNF non-forest in 2020, against 7.5 % for undetected mask cells that were FNF forest in 2017. By drop year: 2019 has 9 of 22 forest-in-2017 cells lost, 2020 has 1 of 17.
  - Sentinel-2 FIM windows 2017 and 2025 (owner-approved; FIM 2017 has median n_obs 1 over the mask and 3 items): for detections with drop years 2018 to 2024 (319 cells, 292 with both windows valid), the S2 NBR fell between the windows in 83.9 % of cells (median loss 0.155 NBR), against 39.4 % of undetected mask cells (median loss -0.020); AUC of case over control 0.83 (0.80 where both windows have n_obs >= 3, 10 detections). Per drop year the direction agreement is 99 % (2022), 92 % (2023) and 89 % (2024) but only 57 % (2019), 6 % (2020) and 12 % (2021): drops in 2020 and 2021 show a net S2 NBR gain by 2025, which regrowth within four to five years would produce but which is also what a false detection would show. The S2 windows cannot tell these apart.
  - Stratified seeded sample of 60 detections with annual and per-scene trajectories: `validation_sample.csv` and `validation_sample_scenes.csv`.
