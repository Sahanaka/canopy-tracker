# 0036 — Field targets, GPS rule, clock tolerance and homogeneous area

- **Status:** proposed (approved as part of the M1.9 plan; this record awaits review)
- **Date:** 2026-12-22
- **Task:** M1.9 (resolves open items of ADR 0008)

## Context

ADR 0008 left open the GPS cut-off, hand-placed points, the clock tolerance, the minimum homogeneous area and the
"dominant" rule.

## Decision

- **Target:** the centre of the unit's deepest cell (M1.7) or the control cell centre. Edge margins of the drawn 94:
  74 targets are 15 m from the unit edge; of the 10 kept patches without a core cell, 2 have 15 m and 8 have 21.2 m
  (only a diagonal neighbour is outside). The sheet flags every patch without a core cell.
- **GPS rule:** a point counts for a unit if it lies inside the unit and at least `gps_accuracy_m` from its edge.
  Android reports accuracy as a 68th-percentile radius
  (https://developer.android.com/reference/android/location/Location#getAccuracy()).
- **Sensitivity:** smaller reported values are raised to 6.99 m (multi-frequency) and 9.13 m (single-frequency), the
  mean DRMS under forest canopy in Purfürst 2022, *Sensors* 22(3):1289, doi:10.3390/s22031289 (15 sites in Germany,
  static fixes of about 10 minutes; best single phone 4.56 m). DRMS is a different statistic from Android's radius,
  the sites are not tropical montane pine, and field fixes will be shorter, so this is indicative.
- **Hand-placed points** (empty accuracy, or `position_source = manual`) are listed and excluded by default; one
  sensitivity row includes them.
- **Clock:** `|gps_time_utc − observed_at| >= 30 min` is flagged, not rejected. A wrong zone setting around +05:30
  shows up in steps of 30 minutes or more. This is a convention.
- **Averaging:** turn QField averaging on; `position_averaged_count` is recorded if available.
- **Homogeneous area** (convention): the 30 m map cell, standing at least 15 m plus the reported accuracy from any
  visible stand edge. "Dominant" is the largest share of upper canopy, with no percentage threshold. Revisit at M2.3.

A second source (Tomaštík et al. 2017, *Forestry* 90(2):187) was in the plan; its full text could not be read
(the publisher blocks automated access), so it is not cited.

## Consequences

- With a 15 m margin, a point of 10 m accuracy counts only within 5 m of the centre of a single-cell unit. Many points
  may fail; the report lists them, and M1.10 should check accuracy before leaving a unit.
