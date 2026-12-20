# 0019 — Landsat inputs, tier, scaling and masking

- **Status:** proposed (recommendations D1, D2 and D5 of docs/plans/M1.5.md; owner approved the plan on 2026-12-20, this ADR awaits acceptance)
- **Date:** 2026-12-20
- **Task:** M1.5

## Context

M1.5 builds annual Landsat composites from 2000 (ADR 0011) on the 30 m grid of ADR 0017. CLAUDE.md fixes the Collection 2 scaling (SR = DN x 0.0000275 - 0.2) and the QA_PIXEL bits (0 fill, 1 dilated cloud, 3 cloud, 4 cloud shadow, 5 snow; 2 cirrus on Landsat 8/9 only) and asks for the bit layouts to be verified per sensor.
Open: which sensors and tiers go in, whether odc-stac scales the data, what else is masked, and what is done with reflectance outside the USGS valid range. Numbers are from `outputs/M1.5/run_summary_cold.json`, `scenes_used.csv`, `t2_dropped_clear_fraction.csv` and the probe in docs/plans/M1.5.md (git-ignored outputs).

Sources read: USGS LSDS-1618 v4.0 (L4-7) Tables 5-1, 5-5, 5-6, 5-7 and sections 2.3, 5.1.2, 5.2, 5.2.1; LSDS-1619 v6.0 (L8-9) Tables 1-1, 6-1, 6-2, 6-3, 6-4. Their bit layouts are tested in `tests/test_masking.py` and `tests/test_landsat.py`.

## Decision

1. **Sensors and tier (D1a).** Landsat 5, 7 (including SLC-off), 8 and 9, tier **T1 only**. The 692 items of the search 1999-12-01 to 2026-11-30 (WRS 141/055, all EPSG:32644, all `L2SP`) give 662 T1 and **30 T2 acquisitions dropped** (L5 7, L7 8, L8 10, L9 5).
   Measured over the AOI, 27 of the 30 have no clear pixel (`qa_clear` and DN != 0) and the other three have 1.4 %, 3.4 % and 4.8 % clear: together 0.096 scene-equivalents against 262.0 for the 662 T1 scenes (0.04 %). T1 is the USGS time-series tier (<= 12 m RMSE geometry).
   Landsat 4 is absent (no scene after 1999). The per-year counts equal ADR 0011 in every calendar year 2000-2025; for 2026 the search holds 1 more L8 and 2 more L9 items than ADR 0011 (items added since).
2. **Scaling happens once.** odc-stac 0.5.3 returns the **raw uint16 DN** for the SR bands and both QA assets: it does not apply the `raster:bands` scale and offset and does not turn fill into NaN. For L5 (2005-09-25), L7 SLC-on (2001-12-11), L7 SLC-off (2008-12-30), L8 (2023-10-29) and L9 (2023-11-06) the odc array equals a rasterio window read exactly
   (`tests/test_landsat_network.py`, marked `network`). `landsat.sr_dn_to_reflectance` casts to float32 before the affine (no uint16 wrap), sets DN 0 to NaN and keeps everything else; `stac.load_landsat_acquisition` raises if odc ever returns anything but uint16.
3. **Mask (D2).** valid = QA_PIXEL clear (`masking.qa_clear`: bits 0, 1, 3, 4, 5, plus bit 2 on L8/9; bit 6 and the confidence bits are never used, LSDS-1618 section 5.2.1(4) and the Table 5-6 footnote) AND QA_RADSAT ok for the four bands used (a saturated band, the L4-7 dropped-pixel bit 9, the L8-9 terrain-occlusion bit 11)
   AND DN != 0 in the four bands AND every index finite. Only red, NIR (`nir08`), SWIR1 (`swir16`) and SWIR2 (`swir22`) are loaded (the indices need no more; EVI is not produced). **No extra dilation** (bit 1 is already the USGS dilation; a k-pixel buffer would be an invented number), no SR_CLOUD_QA, no atmospheric opacity.
4. **Out-of-valid-range reflectance (D5a).** Kept, not masked; shares are logged. The USGS valid range is DN 7273-43636; DN 7273 is reflectance 0.0000075, so "below range" is the same as negative reflectance.

## Results

- **QA flags** (mean share of AOI pixels per acquisition; flags overlap): cloud L5 46.6 %, L7 31.9 %, L8 48.1 %, L9 56.3 %; dilated 5.9 / 4.6 / 6.0 / 6.4 %; cloud shadow 9.5 / 6.8 / 8.7 / 9.5 %; snow 0 in every platform; cirrus (L8/9 only) 23.8 % and 29.2 %. Valid share (`clear_fraction`): L5 0.419, L7 0.423, L8 0.403, L9 0.308; all 662 scenes: mean 0.396, median 0.298.
  **153 of 662 scenes (23.1 %) have no valid pixel** (L8 68, L9 34, L5 26, L7 25); 509 scenes contribute.
- **Cirrus is masked on L8/9 only**, because L4-7 have no equivalent flag: keeping L8/9 cirrus would raise the mean valid share from 0.4032 to 0.4124 (L8) and 0.3076 to 0.3218 (L9). The L5/L7 composites therefore can hold thin-cirrus observations that L8/9 would reject (CFMask also omits thin cloud, LSDS-1618 section 5.2.1(3)); this is an asymmetry between eras, not corrected here.
- **QA_RADSAT:** flagged share of the AOI per scene: L5 3.95 %, L7 12.77 %, L8 0, L9 0 (maximum 100 %, a saturated scene). Nearly all of it is already cloud: the pixels removed beyond QA_PIXEL average 3.5e-5 of the AOI per scene (maximum 1.55 %; only 2 of 662 scenes lose more than 0.1 %).
- **SLC-off:** 117 T1 L7 acquisitions are after 2003-05-31; their DN-fill share (the gaps, not processed to SR, LSDS-1618 section 2.1(5)) averages 22.7 % (SLC-on L7: 0), and their valid share averages 0.384 against 0.539 for SLC-on L7. The gaps are excluded by DN 0 and QA bit 0.
- **Valid range among the kept observations (D5):** share of valid observations with DN below 7273 (negative reflectance): red 0.026 % (pooled 0.014 %), NIR 1.1e-6, SWIR1 1.3e-6, SWIR2 6.1e-6 (maximum in one scene 2.7 % red); above 43636: red 2.7e-7, SWIR1 3.5e-7, SWIR2 1.7e-7, NIR 0.
  Over all pixels, clouds included, 4.8 % of red DN are above the range on average, so the range excludes mostly cloud that QA_PIXEL already masks. The shares are small, so (a) holds. Index values outside [-1, 1] in the annual composites: at most 9.0e-6 (NBR), 0 (NDMI), 7.2e-5 (NDVI) of AOI cells (ADR 0013 D6: not clipped).
- **Edge diagnostic (D2, descriptive):** valid pixels touching (8-neighbourhood) a cloud, dilated-cloud or shadow pixel have a lower median NBR than the other valid pixels of the same scene in 71.7 % of the 459 scenes with at least 30 pixels in both groups; the median difference is -0.0100 (quartiles -0.0291 and +0.0023).
  Edge pixels are slightly more affected, which is expected with undetected thin cloud and shadow edges; the effect on a median of several scenes is small, and no additional buffer is added (that would need a value this data cannot justify).

## Consequences

- **Cirrus asymmetry and cloud edges act together.** L8/L9 mask thin cirrus and L5/L7 cannot, and valid edge pixels next to masked cloud have a lower NBR (median -0.010); an era-boundary step test in M1.6 (ADR 0020) must consider both, not only the sensor offset.
- Cloud and shadow leakage into the annual median is limited by the number of observations, not by extra dilation: see the thin flag (ADR 0021). Years with fewer than three observations cannot reject a contaminated value.
- The L5/L7 versus L8/L9 cirrus asymmetry and the different surface-reflectance processors (LEDAPS for L4-7, LaSRC for L8-9; LSDS-1619 Table 1-1) are sensor-era effects that M1.6 must test at the era boundaries (ADR 0020).
- Revisit D1 if T2 scenes are wanted for a gap (they add 0.04 % of the clear coverage here), D2 if the edge difference matters for a disturbance result, and D5 if a later composite shows many out-of-range values.
