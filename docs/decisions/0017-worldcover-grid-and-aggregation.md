# 0017 — WorldCover on the 10 m and 30 m grids: version, resampling, 30 m aggregation rule

- **Status:** proposed (recommendations D1, D2, D3, D5, D7 of docs/plans/M1.4.md approved by the owner on 2026-12-15; this ADR is accepted in a separate PR after sign-off)
- **Date:** 2026-12-15
- **Task:** M1.4

## Context

M1.4 puts ESA WorldCover on the M1.2 10 m grid and the M1.3 30 m nested grid (ADR 0015), gives a tree mask at both, and reports class shares for the AOI.
`outputs/` is git-ignored, so every number below is reproduced here (source: `outputs/M1.4/run_summary.json` and the CSVs written by `python -m highland.landcover_run`).
WorldCover is a **descriptor of 2020/2021**, not the disturbance mask: M1.4 removes no pixel from any M1.2/M1.3 product (ADR 0018 defines the start-of-period mask).

Facts about the source (Planetary Computer `esa-worldcover`, read from the STAC items and the product reports):

- Two items cover the AOI: `ESA_WorldCover_10m_2021_v200_N06E078` (`esa_worldcover:product_version` 2.0.0) and `ESA_WorldCover_10m_2020_v100_N06E078` (1.0.0).
  `datetime` is null (only `start_datetime`/`end_datetime`), so items are chosen by `product_version` (`landcover.worldcover_item`; zero or two matches raise).
  odc-stac loads a null-datetime item without error (time coordinate taken from `start_datetime`; two items together load with `groupby` id, solar_day or time alike).
- Asset `map`: uint8 COG, nodata 0, EPSG:4326, 36000 x 36000 px, pixel 1/12000 degree (8.333e-5 degree, about 9.2 m at 6.8 N). The native grid is **not** the 10 m UTM grid.
- Classes (10 tree, 20 shrub, 30 grass, 40 crop, 50 built-up, 60 bare/sparse, 70 snow/ice, 80 water, 90 herbaceous wetland, 95 mangroves, 100 moss/lichen). Tree cover is
  "dominated by trees with a cover of 10 % or more", plantations included; perennial woody crops (tea) are tree or shrub, never cropland (PUM v2.0, Table 3).
- Accuracy (PVR v2.0 and v1.1, read directly; the references are 2015-2019 data, updated for 2021; no Sri Lanka-specific figure exists):
  - 2021 v200: overall 76.7 +/- 0.5 % globally, Asia 82.1 +/- 1.0 %; tree class global user's/producer's accuracy 80.0 / 91.9 %, Asia 81.3 +/- 1.8 / 93.4 +/- 1.0 %.
  - 2020 v100: overall 74.4 +/- 0.1 % globally, Asia 80.7 +/- 0.1 %. Per class, user's / producer's (%), global: tree 80.8 / 89.9, shrub 38.6 / 44.1, grass 69.3 / 63.0, crop 81.1 / 76.7,
    built-up 67.7 / 67.9, water 88.5 / 85.0. Asia: tree 83.3 +/- 0.2 / 92.3 +/- 0.2, shrub 18.5 / 9.7, grass 68.9 / 57.9, crop 80.5 / 82.1, built-up 69.6 / 69.1, water 85.5 / 78.7.
  - Commission exceeds omission for tree (it is over-mapped). The PVR states that v100 (2020) and v200 (2021) "cannot be compared to identify changes in land cover".

## Decision

1. **Version (D1a).** The WorldCover tree mask is **2021 v200**. 2020 v100 is loaded too, for the crosstab and for the union in ADR 0018. The margin is thin: the tree class is about equally
   accurate in the two versions (Asia user's accuracy 83.3 % v100 vs 81.3 % v200; producer's 92.3 vs 93.4 %), and v200's higher overall accuracy in Asia (82.1 vs 80.7 %) plus ADR 0009's precedent decide it.
2. **10 m resampling (D2).** The 10 m maps are loaded with odc-stac, **nearest** (a class code is never interpolated), onto the M1.2 grid rebuilt by `stac.s2_10m_geobox` and asserted against ADR 0015 (1001 x 1001, corner
   489180 / 758070, EPSG:32644). The loader equals a direct rasterio nearest `reproject` of the same window (0 of 1,002,001 pixels differ). Nearest never reads about 15 % of the native pixels: of 1,190,281 native
   pixels in the window (the denominator includes the 2-pixel margin), 1,002,001 are read: every one of the 1,002,001 target pixels reads a distinct native pixel. Against the native pixels in the grid footprint (10,010 m square, 100,280,224 m^2 geodesic, native pixel 84.89 m^2, about 1,181,267 pixels, computed once with pyproj) that is 84.8 % (expected 84.9 % from the pixel areas, 84.6 % from the rounded 9.2 m). The effect is a number, not a tuning step: native-pixel shares (pixel centres inside the polygon, 1,177,972 pixels)
   versus 10 m pixel shares differ by at most 0.072 percentage points in any class (2021: tree 71.206 vs 71.153, grass 22.085 vs 22.106, crop 2.393 vs 2.401, built-up 4.142 vs 4.166, bare 0.062 vs 0.062,
   water 0.111 vs 0.111 %; 2020: tree 69.907 vs 69.835, grass 23.869 vs 23.914, crop 1.649 vs 1.655, built-up 2.754 vs 2.774, bare 1.695 vs 1.697, water 0.125 vs 0.125 %).
3. **30 m grid and aggregation (D3b).** Each 30 m cell is the 3 x 3 block of 10 m pixels with the same top-left corner (`terrain.nested_geobox`). 1001 is not a multiple of 3, so the fine grid is padded to 1002 x 1002 and the last
   row and column of cells are read from real WorldCover pixels beyond the 10 m grid (nothing is invented); `aoi_weight` (the share of a cell's 9 pixels whose centre is inside the AOI polygon) says how much of
   each cell is AOI. The FAO 10 % cover cannot be applied to counts, because each WorldCover tree pixel already means at least 10 % canopy in its own pixel. The rule is therefore **majority: more than half of the
   valid pixels are tree (at least 5 of 9; no-data excluded from the denominator)**. It is logic, not a tuned number: the Landsat-sized cell is mostly tree-labelled (analogous to the 0.5 in ADR 0016). `tree_fraction_30m.tif`
   keeps the continuous fraction (tree / valid pixels), and `tree_mask_30m.tif` has four bands: `chosen_majority`, `any` (at least 1 of 9), `majority` (the same mask as `chosen_majority`, kept so the three rule bands are complete) and `all` (every valid pixel), so M1.6 can test sensitivity.
   Rule shares of the AOI on the **nested S2 30 m grid with pixel counts** (cells weighted by `aoi_weight`); they do not carry over to a non-nesting grid (see 4):

   | version | any | majority (chosen) | all | 10 m pixels |
   |---|---|---|---|---|
   | 2021 | 83.58 % | 71.83 % | 56.46 % | 71.15 % |
   | 2020 | 82.80 % | 70.60 % | 54.50 % | 69.84 % |

   Majority is within 0.76 points of the 10 m share (+0.68 in 2021, +0.76 in 2020), so it adds almost no area; "any" adds 12.4 points in 2021 (it keeps stand edges that were partly opened), and "all" loses 14.7 points (edges).
4. **Fraction on non-nesting grids.** `landcover.tree_fraction_native` averages the native pixels (rasterio `average`, area-weighted) onto any grid, for example the Landsat grid of M1.5 whose origins are offset by 15 m (ADR 0011).
   Tests check it against known answers (half- and quarter-pixel shifts give 0.5 and 0.75/0.25; a reprojected vertical edge gives the cell area share to within 0.05).
   The rule shares of 3 are for the nested grid with counts only. On the real Landsat 30 m grid (from `stac.aoi_geobox(..., "landsat")`: 335 x 334 cells, corner 489165 / 758085, 110,889 cells with the centre inside the AOI) the Landsat grid ends at x = 499185 and the 10 m grid at x = 499190, and no AOI pixel is lost (0 AOI pixels outside the Landsat grid), which matters for M1.5/M1.6 cross-indexing; the 2021
   fraction from `tree_fraction_native` gives: **any (fraction > 0) 87.68 %** (86.97 % at fraction > 0.01), **majority (> 0.5) 72.01 %**, **all (>= 0.999) 49.80 %** (mean fraction 0.7121). On the nested grid, native-area and count fractions
   differ by 0.024 on average (p95 0.123, maximum 0.370; AOI-weighted means 0.7116 counts vs 0.7119 native), and 2.01 % of nested cells change their majority outcome between the two; "any" is 87.84 % with the native fraction against 83.58 % with counts.
   The count fraction is a nearest-sampled estimate: it reads about 85 % of the native pixels and skips the rest, which explains the cell differences up to 0.37; the native area average uses all of them and is the better estimate on any grid
   that does not nest. Sliver overlaps (a native pixel touching a cell by a fraction of its area) make "fraction > 0" more inclusive than "at least one pixel" on the nested grid, which is why "any" grows from 83.58 to 87.68-87.84 %.
5. **30 m class map and shares (D7).** The 30 m class is the mode of the 9 pixels; ties go to the centre pixel's class and then to the lowest code. Shares use `aoi_weight`. The mode inflates the majority class:
   2021 tree 72.08 % at 30 m versus 71.15 % at 10 m (grass 21.51 vs 22.11 %).

## Results

AOI = 1,000,000 pixels of 10 m (100 km^2). Class shares (% of valid pixels; class 0 no-data = 0):

| class | 2021 10 m | 2021 30 m mode | 2020 10 m | 2020 30 m mode |
|---|---|---|---|---|
| 10 tree cover | 71.153 | 72.075 | 69.835 | 71.043 |
| 20 shrubland (5 px; 3 px) | 0.000 | 0.000 | 0.000 | 0.000 |
| 30 grassland | 22.106 | 21.507 | 23.914 | 23.494 |
| 40 cropland | 2.401 | 2.315 | 1.655 | 1.558 |
| 50 built-up | 4.166 | 3.950 | 2.774 | 2.519 |
| 60 bare / sparse | 0.062 | 0.045 | 1.697 | 1.262 |
| 80 water | 0.111 | 0.108 | 0.125 | 0.124 |

- Grassland 22.106 % (2021) agrees with ADR 0009's 22.1 % (sanity reference only). Shrubland is essentially absent (5 and 3 pixels): tea, expected to be tree or shrub by definition, is almost all labelled **tree**.
  Tea therefore sits inside the 71 % tree share; it cannot be separated here (Module B / M1.10 field points).
- **2020 vs 2021 (10 m, share of AOI):** 83.16 % of pixels keep their class; 6.17 % are tree in 2020 only and 7.49 % tree in 2021 only; 63.66 % tree in both. Class 30 to 10: 6.81 %; class 10 to 30: 4.99 %.
  Built-up rises from 2.77 to 4.17 % and bare/sparse falls from 1.70 to 0.06 % (27-fold). **These are algorithm plus real change and are not read as change** (PVR v2.0, section 3.2).
- **Independent check, ALOS-2 PALSAR forest/non-forest (25 m; 0.8 arc-second; EPSG:4326; nearest to 10 m; water and no-data excluded):**
  - FNF 2020 versus WorldCover 2021: WorldCover tree 71.20 %, FNF forest (classes 1 and 2) 67.91 % (forest > 90 %: 26.98 %); 22.44 % of WorldCover-tree pixels are FNF non-forest, 18.69 % of FNF-forest pixels are not WorldCover tree;
    agreement 71.33 % (998,014 pixels). FNF 2020 versus WorldCover 2020: tree 69.89 %, 23.44 % of tree is non-forest, 21.21 % of forest is not tree, agreement 69.22 %.
  - FNF forest share (classes 1 and 2; water and no-data excluded), all four readable years, against WorldCover 2021 (non-forest share of WorldCover tree; agreement; forest > 90 % share):
    2017 61.40 % (28.26 %; 69.55 %; 25.48 %), 2018 58.50 % (31.51 %; 67.83 %; 27.14 %), 2019 59.74 % (29.53 %; 69.41 %; 24.00 %), **2020 67.91 % (22.44 %; 71.33 %; 26.98 %)**. 2020 is the outlier: its forest share is 6.5-9.4 points above the
    other years, more than a real change over the AOI is likely to explain, so the 2020 agreement is the most favourable of the four and FNF noise limits what this check can prove.
  - Interpretation caveats: L-band radar has layover and radar shadow on steep slopes (slope median 15 degrees, p99 40 degrees, ADR 0015), which mis-classify some hillsides irrespective of cover. FNF's 25 m pixels and 0.5 ha
    minimum mapping unit against WorldCover's 10 m pixels add edge effects at small patches and stand edges. The disagreement (22-32 % of WorldCover tree called non-forest) is therefore an upper bound on WorldCover error, not an error rate.
  - The 2015 and 2016 items are listed on the catalog but their files answer HTTP 404 (and sit at an older path, possibly with the older 3-class coding), so 2017 is the earliest year used. `landcover.fnf_item` raises for any year outside 2017-2020 and `load_fnf` refuses a file that is not on the v200 path or that holds codes outside 0-4.
  - The non-forest share of WorldCover tree mixes tea, classifier error and real 2015-2021 change; it cannot be split with this data.
- **Input quality** (WorldCover `input_quality`, 60 m, nearest to 10 m, per STAC band descriptions; AOI pixels): 2021 median Sentinel-2 observations used 50 (minimum 46), median invalid share of those observations 44 %
  (5th-95th percentile 36-56 %, maximum 82 %), Sentinel-1 observations 33; 2020: 43 (minimum 42), invalid 51 % (41-62 %, maximum 90 %), Sentinel-1 30. About half of the Sentinel-2 observations were discarded as cloud, so the
  PUM's cloud-artefact warning applies here; the per-pixel quality is not used to mask anything.
- **Class by terrain (descriptive; the DEM is a DSM, ADR 0015)**, 30 m mode, quintile bands of the AOI (cell-weighted): elevation 1008.5 / 1195.8 / 1245.6 / 1282.4 / 1368.3 / 1772.7 m; tree share per band 69.4, 71.3, 73.4, 75.3, 71.0 %,
  grass 22.5, 18.4, 19.7, 21.6, 25.4 %; slope 0 / 8.54 / 12.99 / 17.36 / 23.04 / 61.15 degrees; tree share per band 60.5, 68.6, 73.7, 78.4, 79.1 %; the gentlest quintile has 9.4 % cropland and 8.2 % built-up.
  The DEM reproduces ADR 0015 (minimum 1008.46 m, maximum 1772.69 m, slope p01 1.45, median 15.13, p99 39.94 degrees). Water (class 80) is 0.111 % (1,110 pixels): the PUM notes mountain shadow can be mapped as water; not checked against a known lake here.
- **Per-class Sentinel-2 index distributions** (FIM 2021 composite, 12 scenes, M1.2 settings, median 7 observations per pixel, items sha256 fcb7a08cbce7ee4659697433f77f710e894f9b037ad20d81eb0ba377c7e5ec3a, not compared with the frozen M1.1 list; no terrain flag applied; **not independent**: WorldCover was trained on Sentinel-2 2020/21):
  NDVI median tree 0.755 (p10 0.587, p90 0.831), grass 0.640 (0.453, 0.766), crop 0.576, built-up 0.387; NBR median tree 0.532, grass 0.420. Tree and grass overlap (grass p75 0.715 above tree p25 0.688), so one window's index cannot replace a classification.

## Consequences

- Class codes are never interpolated; the tree fraction comes from counts or a native area average. Majority adds 0.68 points of tree area at 30 m (nested grid, counts) but removes partly opened stand edges, which is why ADR 0018 unions it with "any".
- WorldCover tree is a loose upper set: tea, plantations of every species and native forest are all class 10 (Asia user's accuracy about 81 %); Module B separates them.
- Cost, from the final run recorded in `run_summary.json` (a fresh container, 2026-12-15): 138.2 s wall by `time`; stage times sum to 136.0 s (grid 1.4 s, WorldCover load 6.1 s, shares 0.6 s, 30 m aggregation 0.4 s, union cost and Landsat grid 58.1 s (the pure-Python
  block labelling dominates), input quality 3.7 s, FNF 10.3 s, DEM and terrain 3.4 s, optional S2 window 52.0 s), peak RSS 1.25 GB (0.32 GB without the S2 window), 42 MB on disk. (Earlier runs without the Landsat-grid union cost took 76-92 s.)
- Revisit if M1.10 field points show a cell-level tree-fraction bias, or if WorldCover publishes a version after v200: the version table in `landcover.WC_VERSION` is the only place to change.
