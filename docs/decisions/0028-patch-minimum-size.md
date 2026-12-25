# 0028 — Minimum patch size: 13 cells (weakly supported, owner decision)

- **Status:** accepted by the owner on 2026-12-22 (the 13-cell value was chosen by the owner on 2026-12-22)
- **Date:** 2026-12-22
- **Task:** M1.7

## Context

The ROADMAP requires dropping patches below a minimum area. The approved rule (plan D3) is a patch-level version of the ADR 0025 mirror test: over the 18 non-boundary searchable year pairs, label drop cells (z >= k = 11.5) and rise cells (z <= -k) separately, pool the component sizes, and take the smallest size s at which (rise components >= s) / (drop components >= s) <= q = 0.10. Geolocation does not set a floor above one cell (Landsat Collection 2 Tier 1, 12 m radial RMSE or better, https://www.usgs.gov/landsat-missions/landsat-collection-2-level-1-data). An independence (binomial) argument is invalid because z is spatially correlated (variogram range 11.7 cells, ADR 0024): with independent false cells about 0.08 adjacent pairs would be expected over the 18 pairs (`run_summary.json`, `null.independence_expected_adjacent_pairs`, formula in `null.independence_formula`), while 11 rise components of two cells or more are observed (`null.n_rise_components_ge2`).

## The curve (8-connected, all rises; `outputs/M1.7/null_size_curve.csv`)

958 drop cells and 86 rise cells; 41 rise cells follow a drop in the same cell within 5 years.

| s (cells) | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 12 | 13 | 15 | 21 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| drop components >= s | 145 | 90 | 63 | 55 | 46 | 37 | 32 | 25 | 21 | 20 | 17 | 11 |
| rise components >= s | 22 | 11 | 7 | 7 | 6 | 4 | 4 | 3 | 3 | 2 | 1 | 0 |
| FDR | 0.152 | 0.122 | 0.111 | 0.127 | 0.130 | 0.108 | 0.125 | 0.120 | 0.143 | 0.100 | 0.059 | 0 |
| Poisson SE | 0.032 | 0.037 | 0.042 | 0.048 | 0.053 | 0.054 | 0.063 | 0.069 | 0.082 | 0.071 | 0.059 | 0 |

## Decision

**Minimum size 13 cells (1.17 ha), 8-connected, null from all rises.** This is the literal rule: the first size with FDR <= 0.10. The owner chose it on 2026-12-22 after seeing that it is weakly supported.

What that support is:
- It rests on **2 rise components against 20 drop components** (FDR 0.100, exactly q; Poisson SE 0.071).
- **Resampling the 18 year pairs** (5,000 draws, seed 20261221) moves the rule's answer across **1 to 21 cells** (5th to 95th percentile), median 6 (25th 2, 75th 15).
- **4-connectivity** gives 6 cells (3 rise components).
- **Excluding rises that follow an earlier drop** (they may be recovery) gives **1 cell**, that is no floor, under both connectivities. This variant only knows drops from drop year 2005 on: it cannot see a drop before 2005, so the recovery from the 2004 collapse below stays in it.
- The answer also moves with the detector's settings (`sensitivity.csv`, `rule_min_cells`): 13 cells on the primary and the intersection forest mask, 5 on the union mask, and **3 / 13 / 3** at q = 0.05 / 0.10 / 0.20. A non-monotonic dependence on q is a sign of noise in the estimate, not of structure.

### What the two rise components behind the floor are

Median annual NBR over the component's cells, from the M1.5 stack; extents, overlaps with kept patches and every year are in `outputs/M1.7/null_components_trajectories.csv`:

| rise pair | cells | rows, cols | NBR before, low, after | reading |
|---|---|---|---|---|
| 2005 | 20 | 36-40, 50-58 | 0.72 (2003), -0.01 (2004), 0.54 (2005), 0.72 (2006) | recovery from a 2004 collapse (not searchable: drop years start in 2005) |
| 2006 | 14 | 330-333, 125-132 | 0.67 (2004), 0.10 (2005), 0.61 (2006), 0.65 (2007) | rebound of the kept patch `2005-r327c126` (all 14 cells), itself weakly supported (ADR 0029) |

The next-largest, 12 cells in 2023 (rows 111-115, cols 86-92; 0.76 in 2021, 0.10 in 2022, 0.46 in 2023, 0.60 in 2024), is the recovery of the 2022 patch `2022-r108c091`. So at s >= 13 the null holds one recovery from a real-looking 2004 collapse and the reverse half of a one-year dip (`2005-r327c126`) that is either a short real event or a 2005 composite artefact; neither is independent pixel noise.

The simpler reading of the number: if noise were symmetric, FDR 0.10 would imply about 2 false components among the 22 kept patches. Because at least one of the two rises is recovery, that figure is unreliable as an estimate of false patches in either direction.

13 cells is therefore a conservative display cut, not a measured mapping unit. It does not show that smaller openings are false.

## Sensitivities (`outputs/M1.7/sensitivity.csv`, 8-connected, same year)

| floor, cells | patches | area ha | years with a patch |
|---|---|---|---|
| 1 (none) | 158 | 104.76 | 22 |
| 2 | 100 | 99.54 | 21 |
| 3 | 69 | 93.96 | 17 |
| 6 (FAO 0.5 ha, context only) | 40 | 83.70 | 16 |
| **13 (used)** | **22** | **71.37** | **10** |

## Consequences

- 22 patches (71.37 ha) are kept; **136 components (371 cells, 33.39 ha) are not**, including every detection in 12 of the 22 detection years. They stay in `patches.csv`.
- Zero patches in a year does not mean zero openings in that year.
- `python -m highland.patches_run --min-cells N` produces any other floor. Field points (M1.10) on small components would be the evidence for revisiting this.
