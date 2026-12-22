# 0018 — Start-of-period forest mask for disturbance analysis

- **Status:** accepted by the owner on 2026-12-15 (recommendation D4 of docs/plans/M1.4.md, staged option A; "any" on the Landsat grid is fraction > 0, no epsilon). The early-period threshold is a **provisional assumption**: no value is set here.
- **Date:** 2026-12-15
- **Task:** M1.4

## Context

CLAUDE.md requires land cover to be masked before disturbance analysis (tea, grass and settlements are not forest change), but WorldCover is a 2020/2021 snapshot. A stand opened before 2020 is grass, shrub or bare in WorldCover and would be
masked out, which hides the very signal Module A looks for. The mask M1.6 uses must therefore be valid at the **start** of the period. Numbers below come from `outputs/M1.4/` (ADR 0017); `outputs/` is git-ignored.

What the data say about the snapshot problem in this AOI (10 m pixels, share of AOI):

- WorldCover tree is 71.15 % in 2021 and 69.84 % in 2020. 77.33 % is tree in at least one of the two versions, 63.66 % in both; 6.17 % is tree only in 2020 and 7.49 % only in 2021. The difference between the versions is algorithm plus
  change and cannot be attributed (PVR v2.0, section 3.2), so the union is a cheap way to avoid losing pixels to a version artefact.
- On the nested S2 30 m grid with pixel counts (context only; cells weighted by AOI share): "any tree pixel in 2020 or 2021" covers 88.15 % of the AOI; majority in either year 77.72 %; majority in 2021 only 71.83 %. The "any" union adds 16.32 points beyond the 2021 majority mask.
- Grassland is 22.11 % (2021) and bare/sparse 1.70 % (2020). Patana grassland and stands opened before 2020 are both class 30 or 20 in WorldCover; only an earlier record separates them.
- WorldCover tree is not forest in the FAO sense (more than 0.5 ha, trees above 5 m, canopy above 10 %; FRA 2020) and includes tea; ALOS FNF (2020) calls 22.44 % of WorldCover-2021 tree pixels non-forest. The FAO notes count temporarily unstocked areas expected to regenerate
  within 5 years as forest, which is the sense wanted here.

Options considered (plan D4): (A) WorldCover tree union an early-period high-NBR Landsat component; (B) WorldCover union Sentinel-2 2016-2019 high NDVI/NBR (reaches only 2016, misses 2000-2015 openings, 2016-2017 are thin per ADR 0013);
(C) Hansen GFC treecover2000 + lossyear (hrefs `s3://nasa-maap-data-store`, public access not verified; the original is on Google Cloud, against CLAUDE.md; a Landsat loss product, hence not independent of M1.6);
(D) JRC TMF AnnualChange (not on a CLAUDE.md catalog; needs an ADR 0001 amendment; the owner did not approve it as a source, so it was **not probed**); (E) ALOS FNF 2015 (independent SAR, but only from 2015, and its 2015 and 2016 files are unreadable, see ADR 0017).

## Decision

1. **Definition (staged A).** `forest_start = WorldCover tree (2020 union 2021, at least one tree pixel in the 30 m cell) union early_forest`, evaluated on the 30 m Landsat grid of M1.5.
   - `WorldCover tree` is the "any" union of ADR 0017, **defined on the Landsat grid**: the cell fraction comes from `tree_fraction_native` (area average), and "any" is **fraction > 0 in 2020 or 2021** (the approved D4 wording), cells assigned to 10 m pixels by pixel centre.
     For comparison only, on the nested S2 grid with counts the union covers 88.15 % of AOI cells (10 m pixel union 77.33 %; majority union 77.72 %, which is **not** the rule). Sliver overlaps (a native pixel touching a cell by a small fraction of its area) make the
     Landsat-grid rule more inclusive than the count rule (2021 alone: 87.68 % of the 110,889 Landsat cells with the centre inside the AOI at fraction > 0, 86.97 % at > 0.01, against 83.58 % for the nested count rule; ADR 0017 §4).
   - **What the union costs, on the Landsat grid** (`landsat_grid.union_cost` in `run_summary.json`; Landsat grid 335 x 334 cells, corner 489165 / 758085; union of 2020 and 2021; each 10 m pixel inside the AOI is assigned to a cell by its centre; 1,000,000 AOI pixels):

     | epsilon (fraction >) | union cells | AOI removed | 2021 grass kept | 2021 crop kept | 2021 built-up kept | grass in both years kept |
     |---|---|---|---|---|---|---|
     | 0 (recommended) | 91.38 % | 8.63 % | 70.06 % | 67.72 % | 72.60 % | 61.72 % |
     | 0.01 | 90.82 % | 9.19 % | 68.25 % | 65.39 % | 70.55 % | 59.47 % |
     | 0.1 | 87.57 % | 12.44 % | 57.97 % | 54.51 % | 57.87 % | 46.66 % |

     ("Union cells" is the share of Landsat cells with the centre inside the AOI; "AOI removed" is the share of AOI pixels outside every union cell; the AOI shares of the classes are 2021 grass 22.11 %, crop 2.40 %, built-up 4.17 %, grass in both years 15.78 %.)
     The epsilon matters for the pixels that are the problem, not only for the cell share: 0 against 0.01 moves union cells by 0.56 points but grass-in-both-years kept by 2.25 points (61.72 against 59.47 %), and 0.1 removes 3.8 points more of the AOI and cuts it to 46.66 %.
     Fraction > 0 is the more inclusive choice; the owner accepted it on 2026-12-15 with **no epsilon**, so "any" on the Landsat grid means tree fraction > 0.
     So the WorldCover side is generous, not "cheap": under the rule as defined (epsilon 0) it removes only 8.63 % of the AOI and keeps about 62 % of the long-standing grass and about 68-73 % of the crop and built-up pixels, because a sliver of a single tree pixel admits a cell.
     Those pixels are false positives for forest_start unless the early-period component or M1.6's checks reject them. Sources M1.6 must handle: patana burning (a fire scar looks like a stand opening), tea pruning and plucking cycles
     (tea is tree or shrub class and its NBR swings with the cycle), market-garden and crop cycles (class 40: harvest and fallow look like drops), and construction (built-up 2.77 to 4.17 % between the two versions). **Many of these are large blocks, not noise:**
     the grass-in-both-years pixels kept (epsilon 0) form 4,544 8-connected blocks, 438 of them at least 50 pixels (0.5 ha at 10 m, the FAO area; the M1.7 minimum patch is not yet decided), holding 61.27 % of the kept pixels (epsilon 0.01: 4,744 blocks, 440 of them, 57.25 %;
     epsilon 0.1: 6,103 blocks, 262 of them, 28.32 %), so a minimum patch size alone will not remove them. (Nested S2 grid with counts, context only: 59.34 % of 2021 grass, 56.19 % of crop, 59.44 % of built-up and 47.91 % of grass-in-both kept, 11.85 % of the AOI removed; the Landsat-grid rule keeps more.)
   - `early_forest` is a Landsat component from the M1.5 baseline composite (annual record from 2000, ADR 0011; or 1994-1997 under the gap-tolerant option, if the owner chooses it): pixels whose early-period vegetation index is in the forest range. **No NBR (or NDVI/NDMI) value is set in M1.4**;
     M1.6 derives it from the distribution of the baseline index and records it in its own ADR. Until then the threshold is a provisional assumption: unset.
     **Caveat for that derivation:** separating "tree in both years" from "grass in both years" uses end-of-period labels, which biases the threshold: tea (WorldCover maps perennial woody crops as tree or shrub, so it may be class 10 or 20) sits in the tree group when it is class 10, and stands opened before 2020
     (class 30 now, forest in the early record) sit in the grass group, so the labelled groups are contaminated in exactly the direction that matters. Treat such a threshold as a starting point and check it against M1.10 field points.
2. **Circularity guards (fixed now, applied in M1.6).** Selecting pixels on a noisy high NBR baseline and then looking for NBR drops produces spurious later "drops" (regression to the mean). So:
   - the baseline is a multi-year median, not one year;
   - the baseline years are excluded from the drop search;
   - the selection may use a different index than the one the drop is searched in. NDVI is the more independent swap: it shares NIR with NBR but not SWIR2, whereas NDMI shares NIR and its SWIR1 is strongly correlated with SWIR2. NDVI saturates over dense canopy, so it separates dense forest from open stands less well than the SWIR indices.
3. **Reporting.** M1.6 reports every disturbance result with and without each component (WorldCover union only, early_forest only, both) and with and without the terrain-shadow flag (ADR 0016).
4. **Not used as the mask:** ALOS FNF is a cross-check only (independent, SAR), not an input, because its year-to-year forest share is noisy (61.40 % in 2017, 58.50 % in 2018, 59.74 % in 2019, 67.91 % in 2020). TMF and Hansen GFC are not used (above).
5. **M1.4 itself removes nothing.** `outputs/M1.4/tree_mask_*.tif` describe 2020/2021; they are inputs to this definition, not masks applied to M1.2/M1.3 products. Tea inside the tree class stays inside it until Module B or M1.10 field points separate it.

## Consequences

- The mask is deliberately generous at the WorldCover side: on the Landsat grid at fraction > 0 the union covers 91.38 % of cells and removes 8.63 % of the AOI (nested count grid, context only: 88.15 % of cells, 11.85 % removed). It relies on the rest of M1.6 and M1.7 to reject false candidates. A magnitude threshold on a drop does not distinguish a
  burn, pruning or harvest from an opening, and a minimum patch (the 0.5 ha FAO area is 50 pixels at 10 m, about 5.6 Landsat pixels) does not remove the 438 large grass-in-both-years blocks (see Decision 1). M1.6 must test recovery behaviour and report with and without each component.
- Stands opened before the baseline years of the Landsat record, and never forest in 2020/2021, are invisible to this mask; pixels grassland in both WorldCover years are treated as non-forest **only if they fall outside every union cell**. On the Landsat grid the union keeps 61.72 % of them
  (epsilon 0; 59.47 % at 0.01, 46.66 % at 0.1), whatever their early NBR; the early-period component adds forest, it never removes pixels the WorldCover side admitted. The other 38.28 % (epsilon 0) are non-forest unless the early component admits them. M1.10 field points are the check.
- The mask is only as good as the early-period component, which does not exist until M1.5 delivers the baseline composite: ADR 0018 stays "proposed" with the threshold open until M1.6 can derive it from data.
- Revisit if the owner approves JRC TMF or Hansen GFC as an additional source (each would need its own ADR and an ADR 0001 amendment), or if M1.6's with/without comparison shows the early component dominates the result.

## Amendment (2026-12-22, M1.6)

- **Status:** amendment accepted by the owner on 2026-12-22.

The accepted text above is unchanged. The owner decided, after the M1.6 science review, that the primary start-of-period mask for disturbance analysis is **`early_forest` alone** (baseline NDVI at or above the Gaussian-mixture cut of 0.6629, ADR 0023), not the union of Decision 1 and not the intersection. History: the owner first chose the **intersection** (WorldCover union AND early_forest) on 2026-12-21 after the phase-1 numbers, and changed to `early_forest` alone on 2026-12-22 after the review's numbers below. The union and the intersection are still computed and reported as sensitivities. Full record in ADR 0023. In this note "WorldCover tree" means any tree pixel in the 30 m cell (fraction > 0 in 2020 or 2021), as in Decision 1.

- **Why WorldCover is not a necessary condition.** WorldCover is a 2020/2021 snapshot, which is the bias this ADR was written to avoid. Detection rates at the final k (11.5; cells with a qualifying drop, all AOI cells):

  | Region | Cells | With a qualifying drop |
  |---|---|---|
  | early_forest and WorldCover tree | 74,922 | 1.41 % |
  | **early_forest, no WorldCover tree** | **3,106** | **3.57 %** |
  | WorldCover tree, not early_forest | 26,412 | 0.14 % |
  | neither | 6,449 | 0.11 % |

  The science review found the same pattern at k = 11.75 (3.48 % against 1.37 % in the intersection, 0.12 % for WorldCover without early_forest). Requiring WorldCover tree would remove the cells with the highest detection rate, which are the ones opened before 2020. WorldCover tree without early_forest has the lowest rate, so the union adds little.
- **Cost, stated.** `early_forest` alone covers 70.37 % of AOI cells (78,028 cells) and keeps 52.81 % of the grass-in-both-years 10 m pixels (union 77.51 %, intersection 37.01 %, WorldCover union alone 61.72 %). Part of that 52.81 % may be the pre-2020 openings M1.6 looks for, and part is long-standing grass with a high baseline NDVI; which is which is a field question (M1.10). 14.3 % of detections fall in cells that are grass in both WorldCover years by majority and are flagged `grass_both_wc`.
- **What the Consequences above now mean.** "The early-period component adds forest, it never removes pixels the WorldCover side admitted" describes the union. Under the primary mask the WorldCover side admits nothing by itself: 23.82 % of AOI cells are WorldCover tree with a baseline NDVI below the cut, and they are not searched. That they are mostly post-2003 regrowth is an interpretation, not a result; shaded slopes, tea and cells with few baseline scenes also fall there.
