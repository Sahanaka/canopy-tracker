# 0027 — Patch construction, identifiers and geometry

- **Status:** accepted by the owner on 2026-12-22
- **Date:** 2026-12-22
- **Task:** M1.7

## Context

M1.6 gives a detection year per 30 m cell (1,164 cells, 104.76 ha). M1.7 needs vector patches with stable identifiers for the viewer (M1.8) and the field sheet (M1.9). The plan's D1, D2, D7, D8 and D9 were approved on 2026-12-22. Numbers are from `outputs/M1.7/` (`run_summary.json`, `patches.csv`, `sensitivity.csv`) and the Step 0 probe (`docs/plans/M1.7.md`).

## Decision

1. **8-connectivity.** It matches the cluster counts in ADR 0024/0025, and slanted clearing edges touch diagonally on a 30 m grid. 8-connected: 158 components (58 single cells, largest 149); 4-connected: 179 (74 single cells, largest 140).
2. **Only cells with the same season-year label join.** `adj_year_ids` lists touching components labelled one year earlier or later, so a split stays visible.
3. **Identifier** `{year}-r{row:03d}c{col:03d}` (row and column zero-padded to three digits, e.g. `2005-r013c165`), from the patch's first cell in row-major order (north-west-most), with `pid` = row x 334 + col + 1. It changes only if that cell changes, and is tied to the ADR 0017 grid.
4. **Geometry:** pixel edges, no smoothing, holes kept, MultiPolygon for diagonal links (7 of the 22 kept patches), no clip to the AOI polygon (`at_aoi_edge` flags truncation). Export in EPSG:4326 with 6 decimals (RFC 7946 section 11.2, about 10 cm). **Areas always come from cell counts** (n_cells x 0.09 ha), never from the 4326 geometry: the rounding changes the area of a small polygon by up to 0.4 % (largest relative error 4.2e-3 over all 158 components). The export test is a positional tolerance (vertices within 0.1 m after the round trip).
5. **`patch_id.tif` and `patches.geojson` hold kept patches only** (ADR 0028). Unkept components are not written to the raster; they are all in `patches.csv` (`kept = false`, `reason`), and their `pid` gives their north-west cell. Their cells are also in `outputs/M1.6/disturbance_year.tif`.

## Consequences

- At the 13-cell floor the grouping and connectivity choices change the result: year-blind and +/-1 merging both give 21 patches and 74.25 ha (primary: 22 and 71.37 ha); 4-connectivity gives 20 patches and 66.06 ha.
- An event dated to two adjacent season-years (ADR 0024) is split into two patches, and either half can fall below the floor. Adjacent coupes felled in consecutive years stay separate.
- `adj_year_ids` can name an unkept component; look it up in `patches.csv`.
