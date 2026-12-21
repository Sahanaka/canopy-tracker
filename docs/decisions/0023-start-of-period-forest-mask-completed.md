# 0023 — Start-of-period forest mask: early_forest, intersection as primary, search window

- **Status:** proposed (owner decisions of 2026-12-21 recorded below; the ADR itself is not yet accepted)
- **Date:** 2026-12-21
- **Task:** M1.6
- **Completes / amends:** ADR 0018

## Context

ADR 0018 left the early-period threshold open and defined `forest_start` as the WorldCover any-union plus an early component. M1.5 delivered the pre-SLC-failure baseline (`baseline_preslcoff_none.tif`, 41 scenes, 2000-01-23 to 2003-05-23, ADR 0021). All numbers below come from `outputs/M1.6/` (`run_summary.json`, `forest_mask_thresholds.csv`) on the 335 x 334 grid of ADR 0017 (110,889 cells with the centre inside the AOI).

## Decision

1. **Index.** `early_forest` uses the **NDVI** of the baseline composite, not NBR: the drop search is in NBR, and NDVI is the more independent index (ADR 0018 section 2). Its L5/L7 offsets are irrelevant, because the baseline is almost all ETM+ and the threshold is derived inside the baseline.
2. **Threshold: a Gaussian mixture, equal posterior.** A 2-component mixture on the baseline NDVI of all 110,889 AOI cells (percentiles 1/10/50/90/99: 0.403, 0.577, 0.717, 0.797, 0.833). BIC prefers 2 components over 1 (BIC -213,530 against -234,267, a difference of 20,737). The threshold is **0.6629**. Otsu on the same data gives 0.6658, which agrees.
   - **Caveat:** with 110k cells BIC prefers more components for any skewed, non-Gaussian distribution, so the BIC result does not by itself show a tree/grass split. The agreement with Otsu is the more useful check.
   - **Label-based cut for comparison only:** the Youden cut between WorldCover tree-in-both (45,528 cells, tree fraction >= 0.999 in both years) and grass-in-both (5,294 cells) is 0.7131 (J = 0.502; median NDVI 0.759 and 0.657). It is biased by the labels (tea sits in tree; stands opened before 2020 sit in grass) and is not used.
3. **Primary mask = intersection (owner decision).** `forest_start` = WorldCover any-union (fraction > 0 in 2020 or 2021, ADR 0018) AND `early_forest` (baseline NDVI >= 0.6629). The union is computed and reported as a sensitivity (`forest_union`, `sensitivity.csv`, `threshold_curve_union.csv`). ADR 0018 carries a matching amendment note.

   | Mask | Share of AOI cells | Grass-in-both 10 m pixels kept |
   |---|---|---|
   | WorldCover union only | 91.38 % | 61.72 % |
   | early_forest only | 70.37 % | 52.81 % |
   | Union (accepted in ADR 0018) | 94.18 % | 77.51 % |
   | **Intersection (primary)** | **67.56 %** (74,922 cells) | **37.01 %** |

   Grass-in-both is 15.78 % of the AOI (10 m pixels, centre assignment as in ADR 0018). WorldCover-tree cells with low baseline NDVI are 23.82 % of cells; early_forest outside WorldCover is 2.80 %.
4. **Search window: drop years 2005-2026 (owner decision, plan option b).** The 2003 composite cannot be rebuilt without baseline scenes: only two scenes are dated after 2003-05-31 (2003-09-28 and 2003-11-15, both SLC-off); 3.79 % of AOI cells have one clear observation and none has two or more, so none reaches the n_obs >= 3 rule (ADR 0013 logic). **Openings in 2004 and earlier are not searched.** This also keeps every baseline scene out of every compared pair (ADR 0018 section 2 guard).

## Consequences

- The primary mask is a conservative design choice: it rejects cells that were sparse or low in NDVI in 2000 to 2003, which includes some real forest (shaded slopes, tea, regrowth) and so some real openings. The union result is reported beside it: 1,044 detections against 1,028 for the primary mask at q = 0.10 (different k, see ADR 0025); 148 cells outside the primary mask have a qualifying drop and are not written to the outputs.
- Under the intersection 7.77 % of mask cells are grass-in-both-years by the cell majority rule (WorldCover grass fraction >= 0.5 in both years); 94 of 1,028 detections (9.14 %) fall in such cells and are flagged `grass_both_wc`. Only 0.03 % of mask cells are grass in both years at fraction >= 0.999.
- ALOS FNF stays a cross-check only. Hansen GFC and JRC TMF are still not used.
- Revisit if M1.10 field points show opened pre-2003 stands that the early component rejects.
