# 0021 — Landsat annual composites: season-year, statistic, thin flag, baseline and archive

- **Status:** accepted by the owner on 2026-12-21 (recommendations D4, D6, D7, D9 and D10 of docs/plans/M1.5.md; the 1994-1997 gap-tolerant option stays with the owner, as ADR 0011 left it)
- **Date:** 2026-12-20
- **Task:** M1.5

## Context

M1.5 needs one composite per year from 2000 to now at 30 m for M1.6, plus the early-period baseline that ADR 0018 requires. ADR 0011 showed that Landsat seasonal medians are often empty (SIM) and proposed annual composites; ADR 0013 fixed the median-of-indices statistic and the thin rule for Sentinel-2. Numbers are from `outputs/M1.5/` (git-ignored): `composite_summary.csv`, `scenes_used.csv`, `run_summary_cold.json`, the baseline COGs.

## Decision

1. **Year (D4).** Season-year y is December of y-1 to November of y by Sri Lanka local date (ADR 0010/0011), 2000 to 2026 (27 composites; 2026 is complete to 2026-11-30). **Statistic:** the per-pixel **median of the per-scene indices** (ADR 0013 D2: not an index of medians), over the valid observations of the year.
   Beside it the run writes the per-season observation counts (`n_FIM`, `n_SWM`, `n_SIM`, `n_NEM`), per-sensor counts (`n_L5`, `n_L7`, `n_L8`, `n_L9`), `n_slcoff`, `year_day_median` (day of the season-year, 1 = 1 December) and an **SWM-only median** (`nbr_swm`, `ndmi_swm`, `ndvi_swm`, with `n_obs_swm`) as a phenology-controlled sensitivity layer.
2. **Thin flag (D6).** The ADR 0013 rule: `thin` = 0 for no observation, 1 for 1-2, 2 for 3 or more (a median cannot reject one contaminated value among fewer than three); a season-year is thin when the AOI median `n_obs` is at most 2. No cut is tuned and **no year is dropped**; all share columns (zero, at most 2, at least 3, p10) are written per year.
3. **Baseline (D7a).** `baseline_preslcoff_<method>.tif`: every valid T1 observation dated before the Landsat 7 scan-line-corrector failure (2003-05-31, an instrument event rather than a tuned span), same median-of-indices statistic, with `n_obs`, thin flag, season and sensor counts and the shadow layers of ADR 0022 in sibling files.
4. **Indices (D9).** NBR (nir08, swir22), NDMI (nir08, swir16; moisture, not the green/NIR water NDWI) and **NDVI** (red, nir08), because ADR 0018 allows NDVI as the selection index for `early_forest`. No EVI (ADR 0013 D6). `indices` functions are reused; NaN only where the denominator is 0; no clipping.
5. **Per-scene archive (D10).** `scenes/ls_<sy>.npz` keeps bit-packed valid masks, per-scene indices (float32, compressed), per-scene sun angles, platform, season and day, so M1.6 can compare like with like without re-reading imagery. Kept because the measured size is far below the plan's 1 GB limit (below).

## Results

- **Counts per season-year** (`n_obs` = valid observations per AOI cell; "zero" and "<= 2" are shares of AOI cells in percent; "SWM zero" = share of cells with no SWM observation, where the SWM-only layer is empty; day = AOI median of `year_day_median`):

| season-year | scenes | scenes with a valid pixel | median n_obs | p10 n_obs | zero % | <= 2 % | SWM zero % | day |
|---|---|---|---|---|---|---|---|---|
| 2000 | 5 | 4 | 4 | 3 | 0.00 | 1.5 | 13.2 | 182 |
| 2001 | 12 | 8 | 5 | 4 | 0.00 | 0.0 | 0.0 | 200 |
| 2002 | 18 | 16 | 9 | 7 | 0.01 | 0.8 | 0.1 | 267 |
| 2003 | 8 | 7 | 4 | 2 | 0.00 | 12.3 | 57.3 | 78 |
| 2004 | 35 | 30 | 15 | 12 | 0.00 | 0.0 | 0.0 | 185 |
| 2005 | 23 | 14 | 8 | 5 | 0.00 | 0.0 | 0.0 | 163 |
| 2006 | 30 | 28 | 13 | 9 | 0.00 | 0.0 | 0.0 | 186 |
| 2007 | 27 | 19 | 13 | 10 | 0.00 | 0.0 | 0.0 | 149 |
| 2008 | 21 | 20 | 10 | 6 | 0.00 | 0.9 | 0.3 | 172 |
| 2009 | 35 | 28 | 15 | 12 | 0.00 | 0.0 | 0.0 | 150 |
| 2010 | 18 | 13 | 7 | 5 | 0.00 | 0.0 | 0.0 | 89 |
| 2011 | 13 | 12 | 5 | 4 | 0.00 | 2.8 | 73.8 | 112 |
| 2012 | 15 | 13 | 6 | 4 | 0.00 | 0.4 | 0.0 | 183 |
| 2013 | 23 | 19 | 8 | 5 | 0.00 | 1.5 | 0.0 | 209 |
| 2014 | 23 | 18 | 10 | 8 | 0.00 | 0.0 | 0.0 | 148 |
| 2015 | 22 | 19 | 7 | 4 | 0.29 | 5.4 | 3.8 | 191 |
| 2016 | 22 | 16 | 12 | 9 | 0.00 | 0.0 | 0.0 | 162 |
| 2017 | 23 | 18 | 9 | 7 | 0.00 | 0.0 | 0.0 | 172 |
| 2018 | 22 | 16 | 8 | 5 | 0.00 | 3.9 | 3.0 | 159 |
| 2019 | 22 | 16 | 10 | 8 | 0.00 | 0.0 | 0.0 | 154 |
| 2020 | 19 | 13 | 6 | 3 | 0.05 | 6.0 | 15.5 | 261 |
| 2021 | 21 | 18 | 10 | 8 | 0.00 | 0.1 | 0.0 | 151 |
| 2022 | 38 | 22 | 10 | 7 | 0.00 | 0.0 | 0.0 | 194 |
| 2023 | 43 | 31 | 15 | 9 | 0.00 | 0.0 | 0.0 | 149 |
| 2024 | 42 | 33 | 17 | 13 | 0.00 | 0.0 | 0.0 | 144 |
| 2025 | 41 | 27 | 14 | 11 | 0.00 | 0.0 | 0.1 | 198 |
| 2026 | 41 | 31 | 18 | 12 | 0.00 | 0.0 | 0.0 | 217 |

- **Thin years (AOI median n_obs <= 2): none.** The lowest AOI medians are 4 (2000 and 2003), 5 (2001 and 2011). The cells with at most 2 observations are 12.3 % in 2003, 6.0 % in 2020, 5.4 % in 2015, 3.9 % in 2018 and 2.8 % in 2011 (17 of 27 years have any); cells with no valid observation exist in 2002 (0.0054 %), 2015 (0.29 %) and 2020 (0.053 %).
  The plan's expectation of thin years (from ADR 0011's seasonal counts) does not hold for annual composites. 2012 is flagged `slc_off_only` (L7 SLC-off alone); 2000 has 5 scenes (4 with a valid pixel), all ETM+.
- **Season mix differs by year.** Cells with no SWM observation: 57.3 % in 2003, 73.8 % in 2011, 15.5 % in 2020, 13.2 % in 2000 (the SWM-only layer is empty there); cells with no SIM observation 99.7 % in 2001, 100 % in 2003 and 2005, 82 % in 2010; cells with no NEM observation 95.1 % in 2020. The AOI median observation day ranges from 78 (2003) to 267 (2002).
  An annual median therefore mixes phenology and illumination differently in each year (ADR 0011, ADR 0022).
- **Index ranges (AOI median of the annual composite, 2000-2026):** NBR 0.516 (2012) to 0.590 (2015); NDMI 0.231 (2001) to 0.308 (2015 and 2022); NDVI 0.679 (2012) to 0.780 (2021). Finite share of AOI cells at least 99.71 % in every year (no observation = NaN).
  The step between 2012 and 2013 and the sensor offsets are in ADR 0020.
- **Baseline:** 41 T1 acquisitions dated 2000-01-23 to 2003-05-23 (L7 39, L5 2; 7 of them with no valid pixel). Per AOI cell: median **21** valid observations (p10 19, no cell with 2 or fewer or with none), season means FIM 4.4, SWM 7.0, SIM 4.0 (2.2 % of cells have none), NEM 5.6, median observation day 187, L7 21.0 and L5 0.04 observations on average (96.0 % of cells have no L5 observation), none after the SLC failure.
  AOI percentiles (1, 10, 50, 90, 99): NBR 0.166, 0.362, 0.536, 0.666, 0.740; NDMI -0.027, 0.116, 0.252, 0.367, 0.462; NDVI 0.403, 0.577, 0.717, 0.797, 0.833. Cos i median 0.805 (p01 0.444), no cell flagged. **No threshold is set here** (ADR 0018: derived in M1.6; provisional until then).
- **Cost** (cold run, `run_summary_cold.json`): 20 min 17 s wall; annual stage 1174.7 s (12 to 72 s per season-year, 662 acquisitions, about 1.8 s each including shadow), collect 16.5 s, baseline 17.4 s, peak RSS 739 MB. Disk: 447.0 MB for `outputs/M1.5/` (per-scene archive 306.6 MB, COGs 111.9 MB), against the plan's estimate of under 1.5 GB with the archive.

## Consequences

- **Baseline years are not searchable.** The baseline covers season-years 2000-2003 (to 2003-05-31), so ADR 0018's circularity guard excludes openings in those years from the drop search; M1.6 must state this. The scenes after 2003-05-31 of season-year 2003 are not in the baseline but are in the 2003 composite. The baseline is a single sensor in practice (ETM+, SLC-on); the 1994-1997 option would add TM years and is the owner's call.
- **Compare like with like.** For a year-on-year NBR series M1.6 should also use the SWM-only layer and the per-season counts, and carry `cos_i_mean` differences (ADR 0016, 0022); a drop across 2012 to 2013 or 2003 is confounded by sensor and season mix (ADR 0020).
- 2000 rests on 5 scenes and 2003 and 2011 have large SWM gaps; none of the 27 years is dropped, and the share columns allow any other rule later. Revisit if M1.6 finds the median of fewer than 3 observations drives false drops.
