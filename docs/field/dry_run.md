# Phone dry run (before the first field visit)

This is the hard gate at the start of M1.10 (ADR 0037): record a few test points at home or nearby, copy them back and
check them. **No unit is visited until all five gate items pass.** The fields are described in [`form.md`](form.md).

What is not yet known, and what this run tests: the forms are stored as default styles inside the GeoPackage
(`layer_styles` table). **It is unverified that QField loads them when a `.gpkg` is opened directly**, and nothing here
has been tried on a phone. If drop-downs, defaults or the refusals below are missing, that is a result: note it and
report it. The likely fix is a QField project built in QGIS (ADR 0037).

## Before you start

- **Privacy.** Test points carry your position, and photos can carry it too. Photograph something neutral (no people,
  no house). Keep the dry-run files out of the repository, in particular out of `data/field/`.
- **Use a separate copy of the kit.** Test points stay in the file they were recorded in. Keep an untouched copy of the
  `qfield/` folder, and put a fresh one on the phone before the real trip.
- Keep the phone on Sri Lanka time if you can. The default writes the phone's clock time followed by `+05:30`, so
  elsewhere the recorded time is wrong, and may be rejected as "in the future".

## On the phone

1. Install QField from your phone's app store and allow it to use your location.
2. Copy the kit folder `qfield/` to the phone, for example with a USB cable.
3. Open `highland_field.gpkg` from QField's file browser.
4. Turn positioning on and wait for the accuracy to settle. Add each test point **at your current position**; do not
   place it by tapping the map.
5. Record the four points below. Points 1 to 3 go in the layer `observations`, point 4 in `observations_private`.
   While doing so, make the two checks of the gate:

   - **Gate item 1.** Open every drop-down list, including visit_status in the layer targets, and compare its codes with the table in docs/field/dry_run.md. (For `visit_status`, open target `U01` on
     this test copy and look at the list.)
   - **Gate item 2.** Set opened = yes, leave removal_type empty and try to save: the form must refuse. Set target_id =
     U01, leave inside_outline empty and try to save: the form must refuse.

`point_id`, `observed_at`, `openness_method` and the GPS fields should fill by themselves: do not type them. In
`observer` type a handle, not your name.

| point | layer | what to enter |
|---|---|---|
| 1 | `observations` | `class` = `pine`, `secondary_class` = `eucalyptus`, `opened` = `no`, `canopy_open_pct` = 30, `openness_method` = `visual`, `observer_blind` = `yes`, one photo in `photo_1`, a short note |
| 2 | `observations` | `class` = `grassland`, `opened` = `yes`; try to save now (must be refused); then `removal_type` = `clearfell`, `opened_years_ago` = 2, `replanted` = `no`, `canopy_open_pct` = 90, `openness_method` = `glama` (a test value) |
| 3 | `observations` | `class` = `unsure`, `opened` = `unsure`, `target_id` = `U01`; try to save now (must be refused); then `inside_outline` = `no`, `opening_nearby` = `yes`, `openness_method` = `not_measured`, `canopy_open_pct` left empty |
| 4 | `observations_private` | `class` = `tea`, `opened` = `no`, `canopy_open_pct` = 100, `observer_blind` = `no` |

Codes each drop-down must offer (no more, no fewer):

| field | codes |
|---|---|
| `class` | `pine`, `turpentine`, `eucalyptus`, `native_broadleaf`, `alstonia`, `tea`, `grassland`, `settlement`, `other`, `unsure` |
| `secondary_class` | `pine`, `turpentine`, `eucalyptus`, `native_broadleaf`, `alstonia`, `tea`, `grassland`, `settlement`, `other` |
| `opened` | `yes`, `no`, `unsure` |
| `removal_type` | `clearfell`, `partial`, `burnt`, `landslide`, `infrastructure`, `other`, `unknown` |
| `replanted` | `yes`, `no`, `unsure` |
| `inside_outline` | `yes`, `no` |
| `opening_nearby` | `yes`, `no` |
| `observer_blind` | `yes`, `no` |
| `openness_method` | `visual`, `glama`, `not_measured` |
| `visit_status` (layer `targets`) | `visited`, `no_access`, `unsafe`, `not_attempted` |

Also note anything awkward, for example an optional list that cannot be left empty, or a number box that will not stay
empty.

## Copy back and check

1. Close QField, then copy `highland_field.gpkg` to a folder on the computer outside the repository, together with the
   photo. Nothing in the kit fixes where QField stores photos (its default folder varies by version and device, see
   [`form.md`](form.md)): find the photo file, and recreate the path that `photo_1` holds relative to that folder. If
   `photo_1` is not of the form `photos/<name>.jpg`, gate item 5 fails: report the value as it is. If a file ending `-wal` sits next to the `.gpkg`, copy it too: SQLite can
   hold recent changes there (<https://sqlite.org/wal.html>).
2. Run, with `<folder>` being the folder that contains `photos/`:

   ```
   python -m highland.io --dry-run <folder>/highland_field.gpkg --photo-root <folder>
   ```

   Without a Python environment, attach the `.gpkg` and the photo in the Claude session and it will be checked there.
   The files then hold your test positions, so decide whether you are happy to share them.

`--dry-run` skips only the position checks (AOI polygon and Sri Lanka bounding box) and keeps every other rule. It
refuses files under `data/field/`. It prints the points read per layer (expect 3 and 1), then:

| gate item | how it is judged |
|---|---|
| 1 value maps offer the codes | on the phone only |
| 2 both constraints block saving | on the phone only |
| 3 `gps_accuracy_m` and `gps_time_utc` filled, the time with `Z` or an offset | PASS / FAIL / NOT TESTED |
| 4 `observed_at` like `2026-05-01T10:15:00+05:30` | PASS / FAIL / NOT TESTED |
| 5 photo stored as `photos/<name>.jpg`, and the file present | PASS / FAIL / NOT TESTED |

If the run warns that `removal_type` is missing on a point with `opened = yes`, the phone saved a form it should have
refused: gate item 2 fails.

The exit code is 0 when the points are valid and no item is FAIL. It does **not** mean the gate is passed: items 1 and
2 are your observations, and a NOT TESTED item still has to be tested.

## Report

Send back the output of the command, your answer for items 1 and 2, the phone's operating system and the QField
version. Any failing item becomes a follow-up task before the trip.
