# 0020 — Landsat sensor harmonisation: what was computed, the selection criterion, and the gap

- **Status:** accepted by the owner on 2026-12-21 (recommendation D3 of docs/plans/M1.5.md, with the near-date selection criterion of Decision 3). The owner accepted **no harmonisation (`none`)** as the M1.6 default; the Roy et al. variant was not computed (Decision 2)
- **Date:** 2026-12-20
- **Task:** M1.5

## Context

CLAUDE.md asks that Landsat 8/9 OLI be harmonised against L5/L7 before sensors are mixed in a time series, with the method in an ADR. In season-years the record is L7 alone in 2000, 2002, 2003 and 2012 (2012 SLC-off only); L5 and L7 together in 2001 (L5 has two almost cloud-covered scenes) and 2004-2011; L7 and L8 only in 2013; L8 alone 2014-2021; L8 and L9 from 2022 (the first L9 scene is of December 2021, season-year 2022). Numbers are from `outputs/M1.5/overlap_diagnostic.csv` and `composite_summary.csv`.

What is known from the sources: the C2 SR of L4-7 is made with LEDAPS and that of L8-9 with LaSRC (LSDS-1619 Table 1-1), so the two eras have different atmospheric correction as well as different sensors. About Roy et al. (2016, RSE 185:57-70) the following is **as recorded in the approved plan from the planner's reading of the paper on 2026-12-16; it was not re-verified in this session and is unverified here**:
per-band OLS and RMA transforms between ETM+ and OLI surface reflectance (Table 2), an NDVI transform (Table 3), CONUS data only, LEDAPS applied to both sensors (not LaSRC on OLI), no TM, and no NBR or NDMI transform. Options in the plan: (a) none, (b) Roy Table 2 OLS ETM+ to OLI applied to TM and ETM+ reflectance before the indices (TM treated as ETM+, an assumption), (c) a local fit from the AOI overlaps (only 2013 has L7 with L8, in cloudy SLC-off conditions: weak).

## Decision

1. **Variant `none` is computed and written** (unharmonised reflectance, indices from it). `landsat.harmonise(refl, platform, method, table)` implements `roy2016_ols` (`OLI = intercept + slope x ETM+` per band on 0-1 reflectance, L4/5/7 transformed, L8/L9 passed through) and is unit-tested on a synthetic table.
2. **The Roy et al. coefficients are not in the code and the variant was not run.** The paper's full text could not be retrieved in this session (the PubMed Central page was behind a reCAPTCHA challenge and the Europe PMC full-text service answered HTTP 500), and the coefficients are never typed from memory. The decision between `none` and `roy2016_ols` is left open for the owner.
   The table belongs at the committed location **`data/harmonisation/roy2016_table2.csv`** (not created). `python -m highland.landsat_run --roy-table data/harmonisation/roy2016_table2.csv` reads it and adds the variant `roy2016_ols`. Format: comment lines `# paper: <citation>`, `# table: <number>`, `# regression: OLS` and `# direction: ETM+ to OLI`, then `band,slope,intercept` rows for red, nir08, swir16, swir22 (reflectance 0-1, OLI = intercept + slope x ETM+).
   `landsat.load_roy_table` refuses a file without these provenance lines, with a regression other than OLS or with another direction.
3. **Selection criterion (revised after the science review).** The first version compared each sensor's season-year medians. That is confounded by season: in season-year 2013 the valid L7 scenes are dated 2012-12-25 to 2013-05-18 and 2013-10-09 to 2013-11-10, the valid L8 scenes 2013-05-26 to 2013-11-18, so the L7 to L8 difference mostly reflects dates (`scenes_used.csv`).
   The criterion is now on **near-coincident same-pixel pairs**: an L7 and an L8 scene at most 8 days apart (local dates, in any season-year), both valid at the pixel and inside the AOI; difference = L8 index minus L7 index (`near_date_pairs.csv`, `near_date_pooled.csv`, from the per-scene archive).
   - **Basis for the choice: the L7 to L8 pairs only.** `roy2016_ols` transforms L5 and L7 with the same coefficients, so L5 to L7 rows carry no information for this choice; L5 to L7 and L8 to L9 near-date pairs and all season-year medians are descriptive.
   - The M1.6 default is the variant whose L7 to L8 near-date difference is closer to zero in **both** NBR and NDMI; if the two indices disagree, or if the variant was not run, `none` stays. **How the pairs are summarised is not decided here** (open question below); per pair the table reports n pixels, median and interquartile range.
   - **Weighting, minimum pair size and decision margin: deferred.** The owner accepted `none` on 2026-12-21 without running the Roy variant, so the criterion is not applied now. All three must be decided (none is derived or invented here) before a `roy2016_ols` run could replace `none`.
     1. *Minimum pair size.* It cannot be derived from the data: the eight candidate pair sizes are 0, 0, 8, 180, 504, 5,613, 14,876 and 47,529 pixels, with no natural break.
     2. *Weighting.* The pooled-pixel statistic is dominated by one scene: L7 2013-10-09 is in two pairs holding 62,405 of the 68,710 pooled pixels (90.8 %), and 10,784 pixels are counted more than once (up to 4 times), leaving 57,556 unique pixels (`near_date_weighting.csv`). The result changes with the weighting (variant `none`):

        | weighting | NBR | NDMI | NDVI |
        |---|---|---|---|
        | pooled pixels (68,710) | +0.032 | +0.024 | +0.031 |
        | median of the 6 per-pair medians | -0.002 | -0.007 | +0.056 |
        | mean of the 6 per-pair medians | +0.009 | -0.001 | +0.064 |

        The options are pooled pixels, per pair or per scene, and how a pixel used in several pairs is treated (once, or once per pair); the owner chooses.
     3. *Decision margin.* The per-pair NBR medians run from -0.053 to +0.077, a spread larger than any plausible Roy shift, so a margin below which `none` stays may be needed; whether and how large is for the owner.
   An L8 to L9 difference is reported and not corrected (both are OLI processed with LaSRC).
4. **Default for M1.6: `none`, accepted by the owner on 2026-12-21.** It stays the default unless the Roy Table 2 CSV is supplied at `data/harmonisation/roy2016_table2.csv`, the variant is run and the owner sets the weighting, minimum pair size and margin. M1.6 tests for a step at each sensor-era boundary (2012/2013 and the L5/L7 and L8/L9 transitions).

## Results (variant `none`)

### Near-coincident pairs (basis of the criterion; `near_date_pairs.csv`)

Same-pixel differences, newer minus older sensor, scenes at most 8 days apart (all gaps are exactly 8 days; the sign of the gap says which sensor was first), pixels valid in both and inside the AOI. L7 to L8, all eight candidate pairs (two have no common valid pixel, three have fewer than 600):

| L7 date | L8 date | gap (L8 - L7, days) | pixels | NBR median (IQR) | NDMI median (IQR) | NDVI median (IQR) |
|---|---|---|---|---|---|---|
| 2013-05-18 | 2013-05-26 | +8 | 5,613 | +0.0629 (+0.0233, +0.0970) | +0.0108 (-0.0211, +0.0360) | +0.1989 (+0.1545, +0.2411) |
| 2013-09-23 | 2013-10-01 | +8 | 0 | - | - | - |
| 2013-10-09 | 2013-10-01 | -8 | 47,529 | +0.0203 (-0.0082, +0.0476) | +0.0144 (-0.0109, +0.0381) | +0.0202 (-0.0077, +0.0436) |
| 2013-10-09 | 2013-10-17 | +8 | 14,876 | +0.0770 (+0.0446, +0.1148) | +0.0723 (+0.0503, +0.1022) | +0.0483 (+0.0254, +0.0746) |
| 2013-10-25 | 2013-10-17 | -8 | 180 | -0.0249 (-0.0703, +0.0080) | -0.0245 (-0.0870, +0.0335) | +0.0642 (+0.0255, +0.1208) |
| 2013-10-25 | 2013-11-02 | +8 | 0 | - | - | - |
| 2013-11-10 | 2013-11-02 | -8 | 8 | -0.0533 (-0.0753, -0.0340) | -0.0390 (-0.0626, -0.0162) | -0.0097 (-0.0525, +0.0243) |
| 2013-11-10 | 2013-11-18 | +8 | 504 | -0.0277 (-0.0762, +0.0135) | -0.0431 (-0.1032, -0.0067) | +0.0644 (+0.0386, +0.1028) |

**Pooled L7 to L8 (68,710 pixel-pairs, 57,556 unique pixels, 8 pairs of which 6 have pixels): NBR +0.0324 (IQR +0.0004 to +0.0703), NDMI +0.0242 (-0.0048 to +0.0563), NDVI +0.0312 (+0.0027 to +0.0609).** The pooled median is dominated by one L7 scene (see Decision 3, weighting). The per-pair medians range from -0.053 to +0.077 in NBR with both signs, so one sensor offset is not evident; the science review's own NBR values (+0.062, +0.020, +0.077, -0.023, -0.027, with n 5,734, 47,944, 15,063, 203 and 507) are reproduced in the medians to three decimals; the pixel counts here are 0.6 to 11 % lower because this table counts only pixels inside the AOI polygon, while the review counted the whole grid.
(The review's five pairs are the five with at least 180 pixels; the 8-pixel pair is also listed here.)

Descriptive near-date pooled medians (not a basis for the choice): **L5 to L7** (122 pairs, 80 with pixels, 2,943,867 pixels): NBR -0.0041 (IQR -0.0398 to +0.0325), NDMI +0.0079, NDVI +0.0261 (-0.0075 to +0.0610); **L8 to L9** (187 pairs, 93 with pixels, 2,720,396 pixels): NBR -0.0132 (-0.0444 to +0.0172), NDMI -0.0058, NDVI -0.0128.

### Season-year medians (descriptive; confounded by season and date, see Decision 3)

Paired medians of the per-pixel season-year medians, newer minus older sensor (`overlap_diagnostic.csv`; pixels with data from both sensors; unitless):

| season-year | pair | pixels | median obs. per pixel (older/newer) | NBR | NDMI | NDVI |
|---|---|---|---|---|---|---|
| 2001 | L5 to L7 | 4,407 | 1 / 5 | -0.0390 | -0.0719 | +0.0788 |
| 2004 | L5 to L7 | 110,889 | 9 / 6 | -0.0293 | -0.0187 | +0.0138 |
| 2005 | L5 to L7 | 108,192 | 5 / 3 | +0.0294 | +0.0291 | +0.0586 |
| 2006 | L5 to L7 | 110,518 | 7 / 6 | +0.0080 | +0.0207 | +0.0257 |
| 2007 | L5 to L7 | 110,889 | 6 / 6 | +0.0171 | +0.0185 | +0.0391 |
| 2008 | L5 to L7 | 109,173 | 6 / 4 | -0.0031 | +0.0048 | +0.0470 |
| 2009 | L5 to L7 | 110,888 | 9 / 6 | -0.0101 | -0.0066 | +0.0470 |
| 2010 | L5 to L7 | 106,116 | 4 / 3 | -0.0041 | +0.0052 | +0.0328 |
| 2011 | L5 to L7 | 106,616 | 2 / 3 | +0.0182 | +0.0198 | +0.1033 |
| 2013 | L7 to L8 | 109,919 | 3 / 5 | +0.0202 | +0.0361 | -0.0058 |
| 2022 | L8 to L9 | 110,887 | 5 / 6 | -0.0031 | +0.0002 | -0.0141 |
| 2023 | L8 to L9 | 110,889 | 9 / 5 | -0.0075 | -0.0062 | -0.0084 |
| 2024 | L8 to L9 | 110,889 | 9 / 8 | +0.0001 | +0.0086 | -0.0081 |
| 2025 | L8 to L9 | 110,889 | 10 / 5 | +0.0169 | +0.0152 | +0.0076 |
| 2026 | L8 to L9 | 110,889 | 9 / 8 | -0.0116 | -0.0094 | -0.0072 |

- **L5 to L7 (nine overlap years):** NBR differences range from -0.039 to +0.029 with no consistent sign (median over the years -0.003; mean |difference| 0.018); NDMI -0.072 to +0.029 (median +0.005; mean |difference| 0.022); **NDVI is positive in all nine years** (+0.014 to +0.103, median +0.047).
  The interquartile range of the per-pixel NBR differences in a year is 0.046 to 0.113 wide (for example 2004: -0.057 to -0.005), as large as or larger than most year medians, so one year's median is noisy: it rests on 2 to 9 observations per pixel and the two sensors see different dates.
- **L7 to L8 (2013 only, one overlap year, SLC-off L7):** NBR +0.020, NDMI +0.036, NDVI -0.006, from medians of 3 and 5 observations per pixel. The two sensors' scenes are from different parts of the year (Decision 3), so this does not measure a sensor offset; use the near-date table above.
- **L8 to L9 (2022-2026):** NBR -0.012 to +0.017 (mean |difference| 0.0078, mean -0.0011), NDMI mean |difference| 0.0079; NDVI -0.014 to +0.008. The sign changes between years, so there is no evidence of a constant step; the size is comparable to the year-to-year scatter.
- **AOI median of the annual composite** (`composite_summary.csv`, no land-cover mask, descriptive): season-year 2012 (L7 SLC-off alone) to 2013 (L7 and L8): NBR 0.516 to 0.573, NDMI 0.253 to 0.291, NDVI 0.679 to 0.760. The paired L7 to L8 differences of 2013 above (+0.020, +0.036, -0.006) account for a part of these steps at most;
  the rest comes from the changed season mix (2012 median observation day 183, 2013 day 209; mean observations per pixel in FIM 0.96 then 0.56, in SIM 0.60 then 1.80) and real change, and cannot be separated here. Mean of the AOI medians over 2000-2012 against 2013-2026: NBR 0.538 and 0.566, NDMI 0.256 and 0.290, NDVI 0.707 and 0.763.

## Consequences

- **M1.6 must test for a step at each era boundary** (L5/L7 to L7-only in 2002-2003 and 2012, L7 to L8 in 2013, L8 to L8+L9 in 2022) before reading a drop as change, using the per-pixel sensor counts in every output and the SWM-only layer (ADR 0021). The L5 to L7 NDVI offset is +0.047 in the season-year medians but +0.026 in the near-coincident pairs (NBR -0.004, NDMI +0.008): part of the season-year value is seasonal, and a positive NDVI offset of the order of 0.03 remains. It matters if NDVI is used for the `early_forest` selection of ADR 0018, whose baseline is mostly L7 (39 of 41 scenes).
- Without the Roy table no harmonised data exist. The unharmonised L7 to L8 near-date differences are of the order 0.02 to 0.03 in the pooled medians and range from -0.05 to +0.08 between pairs; whether that matters for a disturbance threshold is for M1.6 to decide from its own threshold, not for this ADR.
- **Near-date pairs still carry atmospheric contamination.** The L7 2013-05-18 / L8 2013-05-26 pair has NDVI +0.199 against NDMI +0.011: too large for a sensor offset. Likely causes (not tested here) are haze or cirrus on L7, which has no cirrus mask, or monsoon-onset green-up between the two dates.
- **Combined caveats for the M1.6 step tests:** thin cirrus is masked on L8/L9 only and not on L5/L7 (ADR 0019), and valid pixels next to masked cloud or shadow have a lower NBR (median -0.010, ADR 0019). Both change the sampled population at the L7 to L8 boundary, so a step test at 2013 must keep both in mind next to the sensor offset.
- Revisit when the Roy table has been supplied and run (complete Decision 2 and 3, then flip Decision 4 if the criterion selects it), and if the owner prefers a local fit (option c), which this data supports only weakly.
