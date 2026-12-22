# Field data

Committed here: GeoJSON files of field points exported from QField (small, public land only). The form, the schema and
the export steps are in [`docs/field/form.md`](../../docs/field/form.md). Check a file with
`python -m highland.io data/field/<file>.geojson`.

Not committed (git-ignored): `photos/` (pictures carry GPS positions) and `private/` (points on private land, same
schema). Never put homes or other people's details in any file.

`design/` holds the M1.9 field sample (`targets_M1.9.geojson`, `design.json`): unit ids and coordinates from our own
map outputs, with each target's distance to the nearest mapped way and that way's type (map data from OpenStreetMap,
https://www.openstreetmap.org/copyright, Open Database License). The field loader does not read this folder. After a
trip, put the `targets` layer export there as `visits_<date>.geojson`.
