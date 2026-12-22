# 0037 — QField bundle, sheet and field-schema additions

- **Status:** proposed (approved as part of the M1.9 plan; this record awaits review)
- **Date:** 2026-12-22
- **Task:** M1.9 (amends ADR 0008 D3)

## Context

The crew needs the targets, the unit outlines, a basemap and the ADR 0008 form on a phone, plus paper. There is no
QGIS in the build environment.

## Decision

- **One GeoPackage** `highland_field.gpkg` (EPSG:4326): `targets` (only `visit_status` and `visit_note` editable),
  `patches`, `below_floor_sampled`, `aoi`, `roads_osm`, and empty `observations` and `observations_private`. It is
  never rebuilt over collected points.
- **Forms:** default QML styles in the GeoPackage `layer_styles` table. **Not verified in QGIS or on a device.** The
  preferred route is a project built once in QGIS by the owner and committed as
  `docs/field/qfield/highland_field.qgz` (no data); the bundle then copies it, and a test checks its layer names.
  Generating the project XML in code was rejected.
- **Basemap:** SWM 2026 Sentinel-2 true colour with the ADR 0031 stretch, multiplied by `0.6 + 0.4 × hillshade/255`
  (display convention), 8-bit COG, 3.1 MB. OSM raster tiles (tile policy) and commercial imagery (licence) rejected.
- **Sheet:** self-contained HTML printed to PDF from a browser (2.4 MB, 94 maps, 50 A4 pages in Chromium). No new
  dependency. No viewer link (unpublished, no deep link).
- **Schema additions**, all optional: `target_id`; `removal_type` (`clearfell`, `partial`, `burnt`, `landslide`,
  `other`, `unknown`; only when `opened = yes`); `replanted` (`yes`, `no`, `unsure`); `position_averaged_count`.
  `targets.visit_status`: `visited`, `no_access`, `unsafe`, `not_attempted` (default).
- The trip's `targets` layer is exported to `data/field/design/visits_<date>.geojson`.

## Consequences

- Without `removal_type`, thinning (which is not mapped) would look like omission.
- The first trip must test the forms and the `observed_at`, `gps_time_utc` and photo defaults on a real device.
