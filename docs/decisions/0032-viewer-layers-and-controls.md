# 0032 — Viewer patches, year filter, below-floor layer and exaggeration

- **Status:** accepted by the owner on 2026-12-22 (plan D4-D7 approved the same day)
- **Date:** 2026-12-22
- **Task:** M1.8

## Context

The labels carry +-1 year uncertainty (ADR 0024), the 13-cell floor is weakly supported (ADR 0028) and three patches
are weakly supported (ADR 0029). The viewer must not hide any of this. 3D is for viewing only.

## Decision

- **Format:** one vector PMTiles (MVT, z10-14, no simplification) with layers `patches`, `below_floor`, `aoi` and
  `dem_outside`, written by GDAL's PMTiles driver through a temporary GeoPackage and `ogr2ogr`. Largest distance of an
  original patch vertex from the decoded boundary: 0.395 m (30 m cells; `outputs/M1.8/vector_tile_check.csv`, written by
  `viewer_checks`). Popup values are not taken from the tiles but
  from `patches_index.json`, which holds the M1.7 values unchanged.
- **Year filter:** two handles from 2005 (first searchable drop year) to 2026. Default mode "event could fall in the
  range" (`year_from <= high` and `year_to >= low`); second mode "label year only" (`low <= year_to <= high`, where
  `year_to` is the label year). Patches and below-floor features both carry `year_from` and `year_to`. Colour is
  discrete viridis by label year. Patch fill opacity is 0.45, so the image shows through.
- **Weak patches** (`2019-r009c110`, `2026-r256c262`, `2005-r327c126`): dashed outline, popup warning and list mark.
  Every patch has a white casing (3.5 px) under its year-coloured outline (2 px): solid, or dashed if weak.
  The ids are fixed in `viewer.py`; `build()` fails if the floor is not 13 cells or an id is missing.
- **Below-floor components** (136, 371 cells): grey outline, off by default, not in the year counts.
- **Exaggeration:** 1x (default), 2x, 3x, always written on the map; back to 1x on reload. A "2D top-down" button
  removes the relief.
- **Scale bar** only in the 2D top-down view (bottom right, above the attribution): in perspective no single scale is
  true.
- **Lower bounds:** the patch list marks areas of patches touching the AOI or forest-mask edge with "≥".
- **Phones** (below 700 px): the attribution starts folded behind MapLibre's "i" button.

## Consequences

- Adjacent years are hard to tell apart by colour; the popup and the list carry the year.
- A new floor or patch set needs the weak list reviewed before the viewer builds.
- `ogr2ogr` from the conda environment is a build requirement. Byte-identical rebuilds were checked on one machine and
  one set of library builds only.
