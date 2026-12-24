# QField field form

This describes the form you fill in on the phone and the GeoJSON file it produces. Field points are used to check the
disturbance map (M1.9) and to train the class map (M2.3). **Every value is what you saw; if you are not sure, say so
(`unsure`) rather than guess.**

## Rules to remember in the field

1. Record what is on the ground now in `class`, and whether you see evidence of canopy removal in `opened` (stumps,
   slash, a gap), **of any age**. A stand opened years ago that is now grass is `class = grassland`, `opened = yes`;
   add `opened_years_ago` if you can estimate it.
2. **Label the area, not the tree.** `class` is the dominant upper-canopy cover type of the homogeneous area around
   you, not the single tree you stand under. If the surroundings are mixed, say so with `secondary_class` and
   `notes`, and where possible stand away from stand edges and roads. For **M2 `class` reference
   points**, stand at least 15 m plus your reported GPS accuracy from any visible stand edge; "dominant" means the
   largest share of the upper canopy, with no percentage threshold (ADR 0036; revisit at M2.3). This edge rule
   does **not** apply to the M1.9 sample units (see below).
3. Stand where you measure and wait for the GPS to settle. Points you place by hand on the map are allowed, but the
   form records them as `position_source = manual`. An empty `gps_accuracy_m` also marks a point as hand-placed.
4. **Privacy:** do not record homes or people. Points on private land go in the `private` layer (see below), never in
   the public file and never in a committed plot. Photos stay out of git.
5. Observer is initials or a handle, never a full name.

## Layer setup in QGIS (once, on the computer)

1. New GeoPackage layer, geometry Point, CRS EPSG:4326 (WGS 84), with the fields in the table below.
2. Set the widgets as listed (Value Map shows a label, stores the code). For `photo_1`..`photo_3` use the Attachment
   widget, storage "relative to project path", and keep the pictures in a `photos/` folder next to the project.
3. Make a second copy of the layer for private land (same fields); export it only into `data/field/private/`.
4. Pack the project for QField with QFieldSync (or QFieldCloud), copy to the phone, and test one point before a trip.

## Fields

Property names are the contract; the loader rejects anything marked "required" that is empty.

| field | type | required | QField widget / default | allowed values |
|---|---|---|---|---|
| `point_id` | text | yes | Text, default `uuid('WithoutBraces')`, not editable | unique across all files |
| `observed_at` | text | yes | Text, "Apply default value on update" **unticked**, default `replace(format_date(now(), 'yyyy-MM-dd HH:mm:ss'), ' ', 'T') \|\| '+05:30'` | ISO 8601 **with offset**, e.g. `2026-05-01T10:15:00+05:30`; not in the future |
| `observer` | text | yes | Text, no default, label "observer (handle only, not your name)" | initials/handle only |
| `class` | text | yes | Value Map | dominant upper-canopy cover type around the point: `pine`, `turpentine`, `eucalyptus`, `native_broadleaf`, `alstonia`, `tea`, `grassland`, `settlement`, `other`, `unsure` |
| `secondary_class` | text | no | Value Map | a second **upper-canopy** component present (e.g. `eucalyptus` mixed into pine); same list but not `unsure` and not equal to `class`; understorey goes in `notes` |
| `opened` | text | yes | Value Map | `yes`, `no`, `unsure`: evidence of canopy removal at the point, of any age |
| `opened_years_ago` | integer | no | Range >= 0 | your estimate in whole years; only allowed when `opened` is `yes` |
| `patch_id` | text | no | Text | id of a mapped disturbance patch if you were visiting one (M1.7) |
| `target_id` | text | no | Text | neutral id of the M1.9 unit you were visiting (`U01`...); copy it from the sheet |
| `removal_type` | text | when `opened` is `yes` | Value Map | `clearfell`, `partial` (thinning or selective felling), `burnt`, `landslide`, `infrastructure` (cleared for a building, road or line), `other`, `unknown`; only when `opened` is `yes`. The form requires it; the loader warns if it is missing |
| `replanted` | text | no | Value Map | `yes`, `no`, `unsure`: new planting on the opened ground |
| `inside_outline` | text | when `target_id` is set | Value Map | `yes`, `no`: are you inside the unit outline in QField |
| `opening_nearby` | text | no | Value Map | `yes`, `no`: an opening within 30 m but outside the unit |
| `observer_blind` | text | no | Value Map | `yes`: you have not opened `design.json`; `no`: you have |
| `canopy_open_pct` | integer | yes, unless `not_measured` | Range 0-100 | 0-100; **must be empty** when `openness_method` is `not_measured` |
| `openness_method` | text | yes | Value Map, default `visual` | `visual`, `glama`, `not_measured` |
| `photo_1`, `photo_2`, `photo_3` | text | no | Attachment, relative to project | `photos/<name>.jpg` (`.jpg`, `.jpeg`, `.png`), `/` separators, no `..` |
| `gps_accuracy_m` | real | no | default `@position_horizontal_accuracy` | number >= 0 (metres) or empty |
| `gps_time_utc` | text | no | default `@position_timestamp` | ISO 8601 date-time in UTC; empty for hand-placed points; a cross-check of the phone clock |
| `position_source` | text | no | default `@position_source_name` | free text; `manual` means placed by hand |
| `position_averaged_count` | integer | no | default `@position_averaged_count` | number of fixes averaged (turn QField position averaging on) |
| `notes` | text | no | Text (multiline) | free text (anything the other fields do not say) |

Class names: `alstonia` is *Alstonia macrophylla*, an **invasive alien** in Sri Lanka that colonises opened pine
stands. `turpentine` is *Syncarpia glomulifera*. `tea`, `grassland`, `settlement` and `other` are all "other" for the
class map (`highland.io.OTHER_GROUP`); they are kept apart because tea and grass confuse the disturbance map.

Notes on the entries:

- **Canopy openness** is defined per method and the two are different quantities, never compared or pooled:
  - `visual`: your estimate of the % of sky **not blocked by canopy when looking straight up** (100 minus vertical
    cover). Coarse and observer-dependent: round to the nearest 5-10 %.
  - `glama`: hemispherical canopy openness as reported by GLAMA from a hemispherical photo (Tichy 2016,
    doi:10.1111/jvs.12350); it is angle-weighted, not the same as vertical cover. Smartphone apps also differ from each
    other.
  - `not_measured`: you could not judge it; leave `canopy_open_pct` empty. No openness classes are defined here.
- **Time:** the default stamps the phone's local clock, so keep the phone on Sri Lanka time and leave "Apply default
  value on update" unticked for `observed_at` (otherwise editing a point later would overwrite the time).
  `gps_time_utc` is the satellite clock, to cross-check the phone clock. Times without an offset are rejected (not
  guessed); the loader converts to UTC.
- **`unsure`:** `class = unsure` and `opened = unsure` are honest answers, reported as separate counts.
  `opened = unsure` is left out of the comparison with the map; `class = unsure` is left out of class training
  (`highland.io.REFERENCE_CLASSES` is the class list without `unsure`).
- **GPS accuracy:** recorded, never filtered here. Sensor accuracy can be optimistic under canopy and on steep slopes.
  For the M1.9 comparison a point counts for a unit if it lies inside it, no farther from the target than the unit's
  edge margin, and `inside_outline` is `yes`; hand-placed points are reported apart (ADR 0036). The accuracy value
  is used only in a sensitivity rule (ADR 0038).
- **Photos:** QField's default picture folder and file name vary by version and device, so after the first point check
  that the exported `photo_1` value looks like `photos/....jpg`. Copy the picture files into `data/field/photos/`
  (git-ignored) if you want the loader's `photo_root` check.

## M1.9 field-check trip

`python -m highland.field_run` writes `outputs/M1.9/qfield/highland_field.gpkg` (layers `targets`, `units` with all
outlines, `roads_osm`, `aoi`, and the empty `observations` and `observations_private`) and a printable sheet
(`outputs/M1.9/sheet/index.html`). Units have neutral ids (`U01`...). The sheet and phone do not say what the map shows
there, on purpose: **do not look it up before or during the trip.**

- Take units in the order of the visit schedule and **stop after number 43** (ADR 0039, proposed). The sheet and the
  phone list more units; leave those after number 43 alone.
- Set `visit_status` on the `targets` layer for **every unit up to number 43** (`visited`, `no_access`, `unsafe`,
  `not_attempted`). A unit you cannot reach counts as a missing answer: do not replace it.
- **Every visits export must include the statuses from earlier trips**: keep using the same project, and do not start
  from a fresh copy of the GeoPackage.
- **Stand at the target** and check in QField that you are inside the unit's outline; record that in `inside_outline`.
  Put the unit id in `target_id`.
- **Judge the unit itself** (for a single cell, the 30 m square), not your wider surroundings: `opened`, and if yes
  `removal_type` (required).
- Then record in `opening_nearby` whether there is an opening within 30 m but outside the unit.
- A point counts when it lies inside the unit, no farther from the target than the unit's edge margin, and
  `inside_outline` is `yes` (ADR 0036). Turn on QField position averaging and wait for the accuracy to settle.
  Hand-placed points are not counted by default.
- Export **only** the `targets` layer to `data/field/design/visits_<date>.geojson` (no private information in
  `visit_note`). It holds nothing from OpenStreetMap; never export `roads_osm` or any layer with road values into
  `data/field/`.
- Set `observer_blind` to `yes` only if you have not opened `data/field/design/design.json`.

**Hard gate at the start of M1.10: a dry run on the phone, before any unit is visited.** Record test points, export
them, run `python -m highland.io` on the export, and check:

1. every value map offers the codes of the field table;
2. both hard constraints block saving (`removal_type` when `opened = yes`; `inside_outline` when `target_id` is set);
3. `gps_accuracy_m` and `gps_time_utc` fill by default, the time with `Z` or an offset;
4. `observed_at` has the form `2026-05-01T10:15:00+05:30`;
5. a photo is stored as `photos/<name>.jpg`, relative to the project.

If any check fails, fix the forms (or build the `.qgz`) before the trip.

Step-by-step procedure with four test points, and a check that reads the `.gpkg` directly (`--dry-run`):
[`dry_run.md`](dry_run.md).

## Export to GeoJSON

In QGIS: right-click the layer, Export, Save Features As, format GeoJSON, CRS EPSG:4326, layer option `RFC7946=YES`.
Save public points as `data/field/<date>-<name>.geojson` and private-land points into `data/field/private/`.
The `private` flag comes only from that folder: a private-land file kept or passed from anywhere else is
treated as public, so always move it into `data/field/private/` before validating or analysing.

## Check the file

```
python -m highland.io data/field/<file>.geojson
```

It prints the counts by class, or every problem found at once (file, point, rule, value). It never edits the file. In
Python: `highland.io.load_field_points()` returns points in EPSG:4326 with times in UTC; reproject with
`highland.aoi.to_utm` for metre work. Each row has `private` (True for files in `data/field/private/`) and `source_file` (path relative to `data/field/`). Points must lie inside the AOI polygon (`data/aoi/aoi.geojson`); until that file
exists the Sri Lanka bounding box is used and a warning is logged.
