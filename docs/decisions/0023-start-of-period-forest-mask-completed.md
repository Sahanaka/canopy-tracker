# 0023 — Start-of-period forest mask: early_forest alone, and the search window

- **Status:** proposed (owner decisions of 2026-12-21 and 2026-12-22 recorded below; the ADR itself is not yet accepted)
- **Date:** 2026-12-22
- **Task:** M1.6
- **Completes / amends:** ADR 0018

## Context

ADR 0018 left the early-period threshold open and defined `forest_start` as the WorldCover any-union plus an early component. M1.5 delivered the pre-SLC-failure baseline (`baseline_preslcoff_none.tif`, 41 scenes, 2000-01-23 to 2003-05-23, ADR 0021). All numbers below come from `outputs/M1.6/` (`run_summary.json`, `forest_mask_thresholds.csv`, `threshold_curve*.csv`) on the 335 x 334 grid of ADR 0017 (110,889 cells with the centre inside the AOI).

## Owner decisions, in order

1. **2026-12-21:** the primary mask is the **intersection** of the WorldCover any-union and `early_forest`; drop years 2005 to 2026; q = 0.10.
2. **2026-12-22, after the science review:** the primary mask is **`early_forest` alone**. The reason is in Decision 3. q = 0.10 and drop years 2005 to 2026 stay. k is recomputed on the new mask's curve.

## Decision

1. **Index.** `early_forest` uses the **NDVI** of the baseline composite, not NBR: the drop search is in NBR, and NDVI is the more independent index (ADR 0018 section 2). Its L5/L7 offsets are irrelevant, because the baseline is almost all ETM+ and the threshold is derived inside the baseline.
2. **Threshold: a Gaussian mixture, equal posterior.** A 2-component mixture on the baseline NDVI of all 110,889 AOI cells (percentiles 1/10/50/90/99: 0.403, 0.577, 0.717, 0.797, 0.833). BIC prefers 2 components over 1 (BIC -213,530 against -234,267, a difference of 20,737). The threshold is **0.6629**. Otsu on the same data gives 0.6658, which agrees.
   - **Caveat:** with 110k cells BIC prefers more components for any skewed, non-Gaussian distribution, so the BIC result does not by itself show a tree/grass split. The agreement with Otsu is the more useful check.
   - **Label-based cut for comparison only:** the Youden cut between WorldCover tree-in-both (45,528 cells, tree fraction >= 0.999 in both years) and grass-in-both (5,294 cells) is 0.7131 (J = 0.502; median NDVI 0.759 and 0.657). It is biased by the labels (tea sits in tree; stands opened before 2020 sit in grass) and is not used.
3. **Primary mask = `early_forest` alone (owner, 2026-12-22).** `forest_start` = baseline NDVI >= 0.6629 (78,028 cells). The intersection and the union are computed and reported as sensitivities. Why WorldCover tree is not a necessary condition (qualifying drops at k = 11.5, all AOI cells, `run_summary.json` `final.regions`):

   | Region | Cells | With a qualifying drop |
   |---|---|---|
   | early_forest and WorldCover tree (the intersection) | 74,922 | 1.41 % |
   | early_forest, no WorldCover tree | 3,106 | **3.57 %** |
   | WorldCover tree, not early_forest | 26,412 | 0.14 % |
   | neither | 6,449 | 0.11 % |

   The review found the same at k = 11.75: 3.48 % in the 3,106 cells, 1.37 % in the intersection, 0.12 % for WorldCover tree without early_forest. WorldCover is a 2020/2021 snapshot; as a necessary condition it removes the cells most likely to be pre-2020 openings, which is the bias ADR 0018 exists to avoid.

   | Mask | Share of AOI cells | Grass-in-both 10 m pixels kept |
   |---|---|---|
   | WorldCover union only | 91.38 % | 61.72 % |
   | **early_forest alone (primary)** | **70.37 %** (78,028 cells) | **52.81 %** |
   | Union (accepted in ADR 0018) | 94.18 % | 77.51 % |
   | Intersection | 67.56 % (74,922 cells) | 37.01 % |

   Grass-in-both is 15.78 % of the AOI (10 m pixels, centre assignment as in ADR 0018).
4. **Search window: drop years 2005-2026 (owner decision, plan option b).** The 2003 composite cannot be rebuilt without baseline scenes: only two scenes are dated after 2003-05-31 (2003-09-28 and 2003-11-15, both SLC-off); 3.79 % of AOI cells have one clear observation and none has two or more, so none reaches the n_obs >= 3 rule (ADR 0013 logic). **Openings in 2004 and earlier are not searched.** This also keeps every baseline scene out of every compared pair (ADR 0018 section 2 guard).

## Consequences

- **The cost of the primary mask.** 52.81 % of grass-in-both-years pixels stay in the mask. Some may be the pre-2020 openings M1.6 looks for; some are long-standing grass with a high baseline NDVI. Of 1,164 detections, 166 (14.3 %) are in cells that are grass in both years by majority (grass fraction >= 0.5; 4.6 % at >= 0.999) and carry `grass_both_wc`; 11.04 % of mask cells are such cells. Field points (M1.10) decide.
- Cells that are WorldCover tree but have baseline NDVI below the cut (26,412 cells, 23.82 % of the AOI) are not searched. That they are mostly regrowth since 2003 is an interpretation. An opening of a stand that was already sparse in 2000 to 2003 is not detected.
- Sensitivities (q = 0.10, each with its own curve): union mask 1,044 detections (k = 11.5), intersection 1,028 (k = 11.75), primary 1,164 (k = 11.5). 44 cells outside the primary mask have a qualifying drop and are not written to the outputs.
- ALOS FNF stays a cross-check only. Hansen GFC and JRC TMF are still not used.
- Revisit if M1.10 field points show that the early component admits long-standing grass or rejects real forest.
