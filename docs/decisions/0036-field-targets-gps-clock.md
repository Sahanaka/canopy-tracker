# 0036 — Field targets, GPS rule, clock tolerance and homogeneous area

- **Status:** proposed (approved as part of the M1.9 plan; this record awaits review)
- **Date:** 2026-12-22
- **Task:** M1.9 (resolves open items of ADR 0008)

## Context

ADR 0008 left open the GPS cut-off, hand-placed points, the clock tolerance, the minimum homogeneous area and the
"dominant" rule.

## Decision

- **Target:** the centre of the unit's deepest cell (M1.7) or the control cell centre. Edge margins of the drawn 94:
  74 targets are 15 m from the unit edge; of the 10 kept patches without a core cell, 2 have 15 m and 8 have 21.2 m.
- **Where the crew stands:** at the target, judging the unit itself (for a single cell, the 30 m square), and saying
  separately whether there is an opening within 30 m outside it. The "15 m plus accuracy from any visible stand edge"
  rule applies to **M2 `class` reference points only**.
- **GPS rule:** a point counts for a unit if it lies inside the unit, its distance to the target is at most the edge
  margin, and the crew ticks `inside_outline = yes` against the outline in QField.
- **Sensitivity (accuracy-margin rule):** the point counts only if it is at least its reported accuracy from the edge;
  repeated with smaller values raised to 6.99 m (multi-frequency) and 9.13 m (single-frequency), the mean DRMS under
  forest canopy in Purfürst 2022, *Sensors* 22(3):1289, doi:10.3390/s22031289 (15 sites in Germany, static fixes of
  about 10 minutes). DRMS is a different statistic from Android's radius, the sites are not tropical montane pine, and
  field fixes are shorter, so this is indicative.
- **Why the primary rule changed.** Android reports accuracy as a 68th-percentile radius
  (https://developer.android.com/reference/android/location/Location#getAccuracy()). Taking the error as a circular
  Gaussian with σ = r68/1.5096, the probability that a fix taken at the target is rejected is
  (`outputs/M1.9/design/gps_rejection.csv`, a model, not a measurement):

| reported r68 (m) | σ (m) | target rule, margin 15 m | margin 21.2 m | margin 45 m | accuracy rule, single cell |
|---|---|---|---|---|---|
| 3 | 1.99 | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| 5 | 3.31 | 0.0000 | 0.0000 | 0.0000 | 0.0051 |
| 6.99 | 4.63 | 0.0053 | 0.0000 | 0.0000 | 0.1603 |
| 9.13 | 6.05 | 0.0462 | 0.0021 | 0.0000 | 0.5535 |
| 10 | 6.62 | 0.0770 | 0.0060 | 0.0000 | 0.6979 |
| 15 | 9.94 | 0.3200 | 0.1027 | 0.0000 | 1.0000 |

- **Hand-placed points** (empty accuracy, or `position_source = manual`) are listed and excluded by default; one
  sensitivity row includes them.
- **Clock:** `|gps_time_utc − observed_at| >= 30 min` is flagged, not rejected. A wrong zone setting around +05:30
  shows up in steps of 30 minutes or more. This is a convention.
- **Averaging:** turn QField averaging on; `position_averaged_count` is recorded if available.
- **Homogeneous area** (convention, M2 reference points): the 30 m map cell, standing at least 15 m plus the reported
  accuracy from any visible stand edge. "Dominant" is the largest share of upper canopy, with no percentage threshold.
  Revisit at M2.3.

A second source named in the plan (Tomaštík et al. 2017) could not be verified and was dropped.

## Consequences

- The primary rule relies on the crew's tick against the outline in QField, which is itself drawn around a GPS position
  with the same error.
- Rejected points are reported by stratum and by the verdict they would have given.
