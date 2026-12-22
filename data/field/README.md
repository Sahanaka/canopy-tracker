# Field data

Committed here: GeoJSON files of field points exported from QField (small, public land only). The form, the schema and
the export steps are in [`docs/field/form.md`](../../docs/field/form.md). Check a file with
`python -m highland.io data/field/<file>.geojson`.

Not committed (git-ignored): `photos/` (pictures carry GPS positions) and `private/` (points on private land, same
schema). Never put homes or other people's details in any file.

`design/` holds the M1.9 field sample: `targets_M1.9.geojson` (neutral unit ids, visit order, coordinates and edge
margins from our own map outputs) and `design.json` (seed, frame sizes, and the mapping from neutral id to map unit and
stratum; **do not read it if you are going to the field**). OSM-derived values in git are only `access_x_m` and the
`share_forest_start_cells_within_*` figures in `design.json` (map data from OpenStreetMap,
https://www.openstreetmap.org/copyright, Open Database License); which units were eligible also depends on OSM. The
field loader does not read this folder. After a trip, put the `targets` layer export there as `visits_<date>.geojson`.
