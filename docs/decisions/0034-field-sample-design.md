# 0034 — Field sample: strata, sizes and order

- **Status:** proposed (the owner approved the M1.9 plan with these defaults on 2026-12-22; this record awaits review)
- **Date:** 2026-12-22
- **Task:** M1.9

## Context

M1.10 visits map patches and takes reference points, and M1.11 reports accuracy against them. Patch visits alone
measure commission error only (ADR 0008), so no-change controls are needed. The M1.7 size floor (ADR 0028) also has
no field evidence yet.

## Decision

Assessment units are the patch or component for detections and the 30 m cell for controls. Four strata, each drawn by
`highland.field.draw_all` with seed **20261222** (one stream per stratum):

| stratum | definition | frame N | drawn n | π = n/N |
|---|---|---|---|---|
| S1 | all kept M1.7 patches (census) | 22 | 22 | 1.0 |
| S2 | below-floor components (< 13 cells) inside the access zone | 135 | 22 | 0.163 |
| S3a | forest-start cells without detection, 8-adjacent to a detection, inside the zone | 1909 | 25 | 0.0131 |
| S3b | the other forest-start cells without detection, inside the zone | 74520 | 25 | 0.000335 |

- The access zone is ADR 0035. Control cell centres lie at least 15 m (half a cell) inside the AOI.
- S3a is the smallest geometric ring, so it adds no chosen number. Omissions of change tend to lie next to mapped
  change (Olofsson, "Accuracy and Area Estimation", NASA NTRS 20250004331, lines 376–382).
- **Sizes are choices, not derived values.** The worst-case standard error of a proportion is 0.5/√n: n = 22 gives
  0.107, n = 25 gives 0.10. S2 matches S1. S3 totals 50, from M1.10's "~30 pine and ~20 native" reference points,
  split 25/25; the split is a choice. 94 units is many field days.
- **Order.** `visit_order` is a seeded random permutation within each stratum, so any completed prefix is a simple
  random sample. Cards are grouped by area for routing, but no unit is dropped for convenience.
- Simple random sampling is used rather than systematic sampling, although the same chapter prefers systematic
  selection for field visits (lines 185–193), because it keeps the prefix property.
- The sample of record is `data/field/design/`. The `design` stage refuses to replace it unless `--resample` is given.

The draw holds 3 weak kept patches (ADR 0029). S2 component sizes: 17 of 1 cell, 2 of 2, 2 of 6, 1 of 7.

Rejected: patches only (no omission estimate); a WorldCover-grass stratum (kept as a note on the sheet); controls
over the whole AOI (non-forest is outside Module A).

## Consequences

- Every unit in each frame has a known, non-zero inclusion probability (same chapter, lines 149–152), inside the access
  zone only.
- With n near 22–25, 95 % intervals are roughly ±0.2; M1.11 must report them.
- Non-response (permission, safety) breaks the random-sample property; it is recorded with a reason and flagged.
- The sheet prints each unit's stratum, so the observer is not blind to whether the map says it changed.
