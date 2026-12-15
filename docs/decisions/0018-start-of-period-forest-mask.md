# 0018 — Start-of-period forest mask for disturbance analysis

- **Status:** proposed (recommendation D4 of docs/plans/M1.4.md, staged option A, approved by the owner on 2026-12-15; accepted in a separate PR after sign-off). The early-period threshold is a **provisional assumption**: no value is set here.
- **Date:** 2026-12-15
- **Task:** M1.4

## Context

CLAUDE.md requires land cover to be masked before disturbance analysis (tea, grass and settlements are not forest change), but WorldCover is a 2020/2021 snapshot. A stand opened before 2020 is grass, shrub or bare in WorldCover and would be
masked out, which hides the very signal Module A looks for. The mask M1.6 uses must therefore be valid at the **start** of the period. Numbers below come from `outputs/M1.4/` (ADR 0017); `outputs/` is git-ignored.

What the data say about the snapshot problem in this AOI (10 m pixels, share of AOI):

- WorldCover tree is 71.15 % in 2021 and 69.84 % in 2020. 77.33 % is tree in at least one of the two versions, 63.66 % in both; 6.17 % is tree only in 2020 and 7.49 % only in 2021. The difference between the versions is algorithm plus
  change and cannot be attributed (PVR v2.0, section 3.2), so the union is a cheap way to avoid losing pixels to a version artefact.
- At 30 m (cells weighted by AOI share): "any tree pixel in 2020 or 2021" covers 88.15 % of the AOI; majority in either year 77.72 %; majority in 2021 only 71.83 %. The "any" union adds 16.32 points beyond the 2021 majority mask.
- Grassland is 22.11 % (2021) and bare/sparse 1.70 % (2020). Patana grassland and stands opened before 2020 are both class 30 or 20 in WorldCover; only an earlier record separates them.
- WorldCover tree is not forest in the FAO sense (more than 0.5 ha, trees above 5 m, canopy above 10 %; FRA 2020) and includes tea; ALOS FNF (2020) calls 22.44 % of WorldCover-2021 tree pixels non-forest. The FAO notes count temporarily unstocked areas expected to regenerate
  within 5 years as forest, which is the sense wanted here.

Options considered (plan D4): (A) WorldCover tree union an early-period high-NBR Landsat component; (B) WorldCover union Sentinel-2 2016-2019 high NDVI/NBR (reaches only 2016, misses 2000-2015 openings, 2016-2017 are thin per ADR 0013);
(C) Hansen GFC treecover2000 + lossyear (hrefs `s3://nasa-maap-data-store`, public access not verified; the original is on Google Cloud, against CLAUDE.md; a Landsat loss product, hence not independent of M1.6);
(D) JRC TMF AnnualChange (not on a CLAUDE.md catalog; needs an ADR 0001 amendment; the owner did not approve it as a source, so it was **not probed**); (E) ALOS FNF 2015 (independent SAR, but only from 2015, and its 2015 and 2016 files are unreadable, see ADR 0017).

## Decision

1. **Definition (staged A).** `forest_start = WorldCover tree (2020 union 2021, at least one tree pixel in the 30 m cell) union early_forest`, evaluated on the 30 m Landsat grid of M1.5.
   - `WorldCover tree` is the "any" union of ADR 0017 (88.15 % of AOI cells; 10 m pixel union 77.33 %). Inclusion errors are cheap here: a pixel wrongly kept only adds a candidate whose drop must still pass the M1.6 magnitude test.
   - `early_forest` is a Landsat component from the M1.5 baseline composite (annual record from 2000, ADR 0011; or 1994-1997 under the gap-tolerant option, if the owner chooses it): pixels whose early-period vegetation index is in the forest range. **No NBR (or NDVI/NDMI) value is set in M1.4**;
     M1.6 derives it from the distribution of the baseline index (for example from separation between pixels that are WorldCover tree in both years and pixels that are grass in both) and records it in its own ADR. Until then the threshold is a provisional assumption: unset.
2. **Circularity guards (fixed now, applied in M1.6).** Selecting pixels on a noisy high NBR baseline and then looking for NBR drops produces spurious later "drops" (regression to the mean). So:
   - the baseline is a multi-year median, not one year;
   - the baseline years are excluded from the drop search;
   - the selection may use NDMI or NDVI instead of NBR when the drop is searched in NBR.
3. **Reporting.** M1.6 reports every disturbance result with and without each component (WorldCover union only, early_forest only, both) and with and without the terrain-shadow flag (ADR 0016).
4. **Not used as the mask:** ALOS FNF is a cross-check only (independent, SAR), not an input, because its year-to-year forest share is noisy (61.40 % in 2017, 67.91 % in 2020). TMF and Hansen GFC are not used (above).
5. **M1.4 itself removes nothing.** `outputs/M1.4/tree_mask_*.tif` describe 2020/2021; they are inputs to this definition, not masks applied to M1.2/M1.3 products. Tea inside the tree class stays inside it until Module B or M1.10 field points separate it.

## Consequences

- The mask is deliberately generous at the WorldCover side (88.15 % of cells) and relies on M1.6's magnitude threshold and M1.7's minimum patch (the 0.5 ha FAO area, 50 pixels at 10 m, about 5.6 Landsat pixels) to reject false candidates.
- Stands opened before the baseline years of the Landsat record, and never forest in 2020/2021, are invisible to this mask; pixels grassland in both WorldCover years and low in early NBR are treated as non-forest. M1.10 field points are the check.
- The mask is only as good as the early-period component, which does not exist until M1.5 delivers the baseline composite: ADR 0018 stays "proposed" with the threshold open until M1.6 can derive it from data.
- Revisit if the owner approves JRC TMF or Hansen GFC as an additional source (each would need its own ADR and an ADR 0001 amendment), or if M1.6's with/without comparison shows the early component dominates the result.
