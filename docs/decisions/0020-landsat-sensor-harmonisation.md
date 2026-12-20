# 0020 — Landsat sensor harmonisation: what was computed, the selection criterion, and the gap

- **Status:** proposed (recommendation D3 of docs/plans/M1.5.md, approved 2026-12-20; **the Roy et al. variant was not computed**, see Decision 2, so the choice below is a provisional assumption)
- **Date:** 2026-12-20
- **Task:** M1.5

## Context

CLAUDE.md asks that Landsat 8/9 OLI be harmonised against L5/L7 before sensors are mixed in a time series, with the method in an ADR. In season-years the record is L7 alone in 2000, 2002, 2003 and 2012 (2012 SLC-off only); L5 and L7 together in 2001 (L5 has two almost cloud-covered scenes) and 2004-2011; L7 and L8 only in 2013; L8 alone 2014-2021; L8 and L9 from 2022 (the first L9 scene is of December 2021, season-year 2022). Numbers are from `outputs/M1.5/overlap_diagnostic.csv` and `composite_summary.csv`.

What is known from the sources: the C2 SR of L4-7 is made with LEDAPS and that of L8-9 with LaSRC (LSDS-1619 Table 1-1), so the two eras have different atmospheric correction as well as different sensors. Roy et al. (2016, RSE 185:57-70) give per-band OLS and RMA transforms between ETM+ and OLI surface reflectance (their Table 2) and an NDVI transform (Table 3);
their data are CONUS only, with LEDAPS applied to both sensors (not LaSRC on OLI), they do not cover TM, and they give no NBR or NDMI transform. Options in the plan: (a) none, (b) Roy Table 2 OLS ETM+ to OLI applied to TM and ETM+ reflectance before the indices (TM treated as ETM+, an assumption), (c) a local fit from the AOI overlaps (only 2013 has L7 with L8, in cloudy SLC-off conditions: weak).

## Decision

1. **Variant `none` is computed and written** (unharmonised reflectance, indices from it). `landsat.harmonise(refl, platform, method, table)` implements `roy2016_ols` (`OLI = intercept + slope x ETM+` per band on 0-1 reflectance, L4/5/7 transformed, L8/L9 passed through) and is unit-tested on a synthetic table.
2. **The Roy et al. coefficients are not in the code and the variant was not run.** The paper's full text (the PubMed Central page) could not be retrieved in this session (the page was served behind a reCAPTCHA challenge and the Europe PMC full-text service answered HTTP 500), and the coefficients are never typed from memory.
   `python -m highland.landsat_run --roy-table <csv>` takes a CSV `band,slope,intercept` (bands red, nir08, swir16, swir22) copied from Table 2; with it the run adds the variant `roy2016_ols` (separate COGs, archives and overlap rows). **The owner or a later session must supply that table; until then this ADR is incomplete.**
3. **Selection criterion (fixed before the data is seen).** Between `none` and `roy2016_ols`, the M1.6 default is the variant with the smaller median |paired difference| in both NBR and NDMI over the L7 to L8 overlap (season-year 2013) and the L5 to L7 overlap years; if the two indices disagree, `none` stays. Paired difference: per-pixel median of the newer sensor's per-scene index minus that of the older sensor, for pixels with at least one valid observation from each, in the same season-year.
   An L8 to L9 difference is reported and not corrected (both are OLI processed with LaSRC).
4. **Provisional default for M1.6: `none`**, an assumption standing in for the criterion until the Roy variant has been run.

## Results (variant `none`)

Paired medians, newer minus older sensor (`overlap_diagnostic.csv`; pixels with data from both sensors; unitless):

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
- **L7 to L8 (2013 only, one overlap year, SLC-off L7):** NBR +0.020, NDMI +0.036, NDVI -0.006, from medians of 3 and 5 observations per pixel. One year cannot separate a sensor offset from the different dates of the two sensors.
- **L8 to L9 (2022-2026):** NBR -0.012 to +0.017 (mean |difference| 0.0078, mean -0.0011), NDMI mean |difference| 0.0079; NDVI -0.014 to +0.008. The sign changes between years, so there is no evidence of a constant step; the size is comparable to the year-to-year scatter.
- **AOI median of the annual composite** (`composite_summary.csv`, no land-cover mask, descriptive): season-year 2012 (L7 SLC-off alone) to 2013 (L7 and L8): NBR 0.516 to 0.573, NDMI 0.253 to 0.291, NDVI 0.679 to 0.760. The paired L7 to L8 differences of 2013 above (+0.020, +0.036, -0.006) account for a part of these steps at most;
  the rest comes from the changed season mix (2012 median observation day 183, 2013 day 209; mean observations per pixel in FIM 0.96 then 0.56, in SIM 0.60 then 1.80) and real change, and cannot be separated here. Mean of the AOI medians over 2000-2012 against 2013-2026: NBR 0.538 and 0.566, NDMI 0.256 and 0.290, NDVI 0.707 and 0.763.

## Consequences

- **M1.6 must test for a step at each era boundary** (L5/L7 to L7-only in 2002-2003 and 2012, L7 to L8 in 2013, L8 to L8+L9 in 2022) before reading a drop as change, using the per-pixel sensor counts in every output and the SWM-only layer (ADR 0021). The NDVI offset of +0.047 between L7 and L5 matters if NDVI is used for the `early_forest` selection of ADR 0018, whose baseline is mostly L7 (39 of 41 scenes).
- Without the Roy table no harmonised data exist, and the unharmonised paired differences in NBR and NDMI are of the order 0.01 to 0.04 against disturbance signals that are expected to be much larger; whether they are small enough is for M1.6 to decide from its threshold, not for this ADR.
- Revisit when the Roy table has been supplied and run (complete Decision 2 and 3, then flip Decision 4 if the criterion selects it), and if the owner prefers a local fit (option c), which this data supports only weakly.
