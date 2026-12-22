# 0028 — Minimum patch size: 13 cells (weakly supported, owner decision)

- **Status:** proposed (the value was chosen by the owner on 2026-12-22)
- **Date:** 2026-12-22
- **Task:** M1.7

## Context

The ROADMAP requires dropping patches below a minimum area. The approved rule (plan D3) is a patch-level version of the ADR 0025 mirror test: over the 18 non-boundary searchable year pairs, label drop cells (z >= k = 11.5) and rise cells (z <= -k) separately, pool the component sizes, and take the smallest size s at which (rise components >= s) / (drop components >= s) <= q = 0.10. Geolocation does not set a floor above one cell (Landsat Collection 2 Tier 1, 12 m radial RMSE or better, https://www.usgs.gov/landsat-missions/landsat-collection-2-level-1-data). An independence (binomial) argument is invalid because z is spatially correlated (variogram range 11.7 cells, ADR 0024): with independent false cells about 0.08 adjacent pairs would be expected over the 18 pairs, while 11 rise components of two cells or more are observed.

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
- **Excluding rises that follow an earlier drop** (they may be recovery) gives **1 cell**, that is no floor, under both connectivities.
- The answer also moves with the detector's settings: with the same rule it is 3 cells at q = 0.05 and at q = 0.20, and 5 cells on the union forest mask (`sensitivity.csv`, `rule_min_cells`).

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
