# 0030 — Viewer terrain from Copernicus GLO-30

- **Status:** accepted by the owner on 2026-12-22
- **Date:** 2026-12-22
- **Task:** M1.8

## Context

The roadmap starts with the open Terrarium tiles on AWS and asks for an ADR on switching to GLO-30 tiles, so that the
view matches the analysis DEM (ADR 0015). The AWS tiles are SRTM on land (acquired circa 2000,
https://github.com/tilezen/joerd/blob/master/docs/attribution.md ; "90 meters nominal
quality" per the joerd documentation), state no vertical datum for Terrarium, add a third-party request to every view
and cannot be used in an offline test.

Measured over the AOI on 2026-12-22 (279 837 pixels of the z13 tiles, both on the same pixels), AWS Terrarium minus
GLO-30: mean +1.74 m, sd 5.33 m, median +2.05 m, 5th/95th percentiles -7.9/+9.1 m, 1st/99th -14.4/+16.4 m, largest
absolute difference 47.0 m (`outputs/M1.8/srtm_minus_glo30.csv`, written by `viewer_run` from cached tiles). The two
differ in sensor, date and possibly datum; this comparison does not separate them.

Sources: https://github.com/tilezen/joerd/blob/master/docs/data-sources.md ,
https://github.com/tilezen/joerd/blob/master/docs/formats.md ,
https://github.com/tilezen/joerd/blob/master/docs/attribution.md ,
https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM/resources/license/License-COPDEM-30.pdf

## Decision

- Heights are **metres above the EGM2008 geoid**, as delivered by GLO-30; no datum conversion is applied.
- Terrain and hillshade come from GLO-30 on the ADR 0015 buffered 30 m grid (1200 m buffer, 414 x 414 cells, 645.8 to
  1903.2 m), encoded as Terrarium (`(R*256 + G + B/256) - 32768` m) in lossless WebP raster PMTiles, z10-13. z13 is the
  smallest zoom whose pixel at this latitude (18.97 m) is no coarser than the grid. No third-party terrain request.
- Terrarium has no no-data value. Tiles reach beyond the DEM, so the edge heights are extended outwards (otherwise the
  DEM ends in a vertical wall down to 0 m) and the area outside the DEM is painted flat grey by the vector layer
  `dem_outside`. The extension is not terrain.
- The first view fits the AOI. The camera limit (`maxBounds`) is the outer box of `dem_outside`, so that narrow and
  wide screens can see the whole AOI.
- Hillshade is MapLibre's `hillshade` layer (`basic`, light 315 degrees anchored to the map, altitude 45, ADR 0015 D7),
  exaggeration 0.35 and highlight opacity 0.15 (display choices so that the shading does not wash out the drape).

## Alignment and tile accuracy

- **Known feature:** the two flattened DEM lake cores of ADR 0016 fall on dark water in the drape, seen in EPSG:3857
  (`outputs/M1.8/lake_alignment.png`). This is a visual check.
- **Actual registration bound:** ADR 0016's result, consistent with zero to within about one DEM cell (30 m), with the
  direction of any offset not determined. Nothing here tightens it.
- **One warping path:** terrain and drape tiles both go through `tiles.render_tile`; vectors are reprojected exactly.
- **Drape tiles** differ from a fresh render by at most 0 DN at every zoom (`drape_tile_check.csv`). That shows the
  stored files match the renderer, not that the renderer is right.
- **Terrain tiles** decode to within 0.002 m (quantisation) of the build renderer at every zoom. Against an exact
  bilinear sample of the DEM at each pixel centre (`terrain_tile_check.csv`):

| zoom | median abs error, m | max abs error, m |
|---|---|---|
| 13 | 0.005 | 0.087 |
| 12 | 0.026 | 0.37 |
| 11 | 1.46 | 14.2 |
| 10 | 4.3 | 34.5 |

  The z10-11 differences come from GDAL's wider kernel when downsampling (smoothing). They are display only.

## Consequences

- The draped patches sit on the same surface that gave `slope_mean` and `elev_mean`.
- It is a surface model: canopy is included, and stands opened since can still look raised. "Data were acquired by
  the TanDEM-X mission between 2011 and 2015" (some gaps are filled from older elevation models):
  https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM .
  12 kept patches are labelled 2005 to 2015 (none is labelled 2015), so were opened before or during the acquisitions;
  the surface there may show either state.
- The terrain tiles (`files.terrain.bytes` in `viewer/data/manifest.json`, 869396 at this build) are committed and must carry the Copernicus DEM notices (in the page and its README).
- First view (`tests/test_viewer_browser.py::test_patches_in_the_first_view`): at 1920 x 1080 all 22 patch centres are
  in the canvas and all 22 patches are rendered; at 390 x 844 only 21 of the 22 centres are, so on a phone one patch
  needs a pan or the patch list.
