# 0030 — Viewer terrain from Copernicus GLO-30

- **Status:** proposed
- **Date:** 2026-12-22
- **Task:** M1.8

## Context

The roadmap starts with the open Terrarium tiles on AWS and asks for an ADR on switching to GLO-30 tiles, so that the
view matches the analysis DEM (ADR 0015). The AWS tiles are SRTM on land (February 2000 surface, "90 meters nominal
quality" per the joerd documentation), state no vertical datum for Terrarium, add a third-party request to every view
and cannot be used in an offline test.

Measured over the AOI on 2026-12-22 (279 837 pixels of the z13 tiles, both on the same pixels), AWS Terrarium minus
GLO-30: mean +1.74 m, sd 5.33 m, median +2.05 m, 5th/95th percentiles -7.9/+9.1 m, 1st/99th -14.4/+16.4 m, largest
absolute difference 47.0 m. The two differ in sensor, date and possibly datum; this comparison does not separate them.

## Decision

- Terrain and hillshade come from GLO-30 on the ADR 0015 buffered 30 m grid (1200 m buffer, 414 x 414 cells, 645.8 to
  1903.2 m), encoded as Terrarium (`(R*256 + G + B/256) - 32768` m) in lossless WebP raster PMTiles, z10-13. z13 is the
  smallest zoom whose pixel at this latitude (18.97 m) is no coarser than the grid. No third-party terrain request.
- Terrarium has no no-data value. Tiles reach beyond the DEM, so the edge heights are extended outwards (otherwise the
  DEM ends in a vertical wall down to 0 m) and the area outside the DEM is painted flat grey by the vector layer
  `dem_outside`. The extension is not terrain.
- The camera is held with `maxBounds` to the buffered extent.
- Hillshade is MapLibre's `hillshade` layer (`basic`, light 315 degrees anchored to the map, altitude 45, ADR 0015 D7),
  exaggeration 0.35 and highlight opacity 0.15 (display choices so that the shading does not wash out the drape).

## Consequences

- The draped patches sit on the same surface that gave `slope_mean` and `elev_mean`.
- It is a surface model of 2011-2015: canopy is included, and stands opened since can still look raised.
- The terrain tiles (0.87 MB) are committed and must carry the Copernicus DEM notices (in the page and its README).
- On wide screens `maxBounds` forces a closer zoom than fits the AOI (at 1920 x 1080, 21 of 22 patches are in the
  first view). Widening it would be harmless to the picture now that the outside is masked.
