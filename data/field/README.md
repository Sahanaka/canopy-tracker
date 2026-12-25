# Field data

Committed here: GeoJSON files of field points exported from QField (small, public land only). The form, the schema and
the export steps are in [`docs/field/form.md`](../../docs/field/form.md). Check a file with
`python -m highland.io data/field/<file>.geojson`.

Not committed (git-ignored): `photos/` (pictures carry GPS positions) and `private/` (points on private land, same
schema). Never put homes or other people's details in any file.

`design/` holds the M1.9 field sample: `targets_M1.9.geojson` (neutral unit ids, visit order, coordinates and edge
margins from our own map outputs) and `design.json` (seed, frame sizes, and the mapping from neutral id to map unit and
stratum; **do not read it if you are going to the field**). The field loader does not read this folder. After a trip,
export **only** the `targets` layer there as `visits_<date>.geojson`; it holds unit ids, visit order, coordinates,
`visit_status` and `visit_note`, and nothing from OpenStreetMap. Never export `roads_osm` into `data/field/`.

Derived from map data from OpenStreetMap (https://www.openstreetmap.org/copyright, Open Database License), all in
`design.json`: `access_x_m`; the `share_forest_start_cells_within_*` figures; N and pi of strata S2, S3a and S3b (also
each unit's pi); `precision`; which units were eligible (the unit list and `s2_outside_zone`); and the OSM query,
snapshot time and hash. `targets_M1.9.geojson` holds no OSM value, though which units it lists depends on OSM.
