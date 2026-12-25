# 0037 — QField bundle, sheet and field-schema additions

- **Status:** accepted by the owner on 2026-12-23 (fix-loop schema changes D6/D7 confirmed)
- **Date:** 2026-12-22
- **Task:** M1.9 (amends ADR 0008 D3)

## Context

The crew needs the targets, the unit outlines, a basemap and the ADR 0008 form on a phone, plus paper. There is no
QGIS in the build environment.

## Decision

- **One GeoPackage** `highland_field.gpkg` (EPSG:4326): `targets` (neutral ids; only `visit_status` and `visit_note`
  editable), `units` (all 94 outlines, id only), `aoi`, `roads_osm` (ODbL notice in the layer description), and empty
  `observations` and `observations_private`. It is never rebuilt over collected points. Last-change times are set to the
  OSM snapshot time, so the same input gives the same bytes.
- **Forms:** default QML styles in the GeoPackage `layer_styles` table. **Not verified in QGIS or on a device.** The
  preferred route is a project built once in QGIS by the owner and committed as
  `docs/field/qfield/highland_field.qgz` (no data); the bundle then copies it, and a test checks its layer names.
  Generating the project XML in code was rejected.
- **Basemap:** SWM 2026 Sentinel-2 true colour with the ADR 0031 stretch, multiplied by `0.6 + 0.4 × hillshade/255`
  (display convention), 8-bit COG, 3.1 MB. OSM raster tiles (tile policy) and commercial imagery (licence) rejected.
- **Sheet:** self-contained HTML printed to PDF from a browser (2.4 MB, 94 maps, 50 A4 pages in Chromium). No new
  dependency. No viewer link (unpublished, no deep link).
- **Schema additions:** `target_id`; `removal_type` (`clearfell`, `partial`, `burnt`, `landslide`, `infrastructure`,
  `other`, `unknown`; only when `opened = yes`, required by the form then, and warned about by the loader if missing, so
  that older points still load); `replanted` (`yes`, `no`, `unsure`); `inside_outline` and `opening_nearby` (`yes`,
  `no`); `observer_blind` (`yes` = the observer has not opened `design.json`); `position_averaged_count`. `targets.visit_status`: `visited`, `no_access`, `unsafe`, `not_attempted`
  (default). No observer default; the form asks for a handle.
- **Hard form constraints:** `removal_type` when `opened = yes`, and `inside_outline` whenever `target_id` is set.
- **The `targets` layer holds no OSM value** (ids, visit order, coordinates, `visit_status`, `visit_note`), because its
  export is committed. Road distance and way type are on the printed sheet and in `outputs/` only.
- **What the observer does not see:** weak (ADR 0029), tea-pruning and majority-WorldCover-grass (`sh_grass_wc > 0.5`)
  caveats. They appear only in the comparison report.
- The trip's `targets` layer is exported to `data/field/design/visits_<date>.geojson`.

## Consequences

- Without `removal_type`, thinning (which is not mapped) would look like omission.
- **Hard gate at the start of M1.10: a dry run on the phone, before any unit is visited.** Record test points, export
  them, run `python -m highland.io` on the export, and check:

  1. every value map offers the codes of the field table;
  2. both hard constraints block saving (`removal_type` when `opened = yes`; `inside_outline` when `target_id` is set);
  3. `gps_accuracy_m` and `gps_time_utc` fill by default, the time with `Z` or an offset;
  4. `observed_at` has the form `2026-05-01T10:15:00+05:30`;
  5. a photo is stored as `photos/<name>.jpg`, relative to the project.

  If any check fails, fix the forms (or build the `.qgz`) before the trip.

## Amendment (proposed, M1.10 preparation)

The accepted text above is unchanged. The gate is run with the procedure in `docs/field/dry_run.md`:
`python -m highland.io --dry-run` reads the two observation layers of the GeoPackage directly (no QGIS export), skips
only the position checks and reports gate items 3-5.
