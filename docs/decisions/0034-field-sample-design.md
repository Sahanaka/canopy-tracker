# 0034 — Field sample: strata, sizes and order

- **Status:** accepted by the owner on 2026-12-23 (sample design, blinding, and the fix-loop changes D4/D8 confirmed)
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
  change (Olofsson, "Accuracy and Area Estimation", NASA NTRS 20250004331, https://ntrs.nasa.gov/citations/20250004331, lines 376–382).
- **Sizes are choices, not derived values.** The worst-case standard error of a proportion is 0.5/√n: n = 22 gives
  0.107, n = 25 gives 0.10. S2 matches S1. S3 totals 50, from M1.10's "~30 pine and ~20 native" reference points,
  split 25/25; the split is a choice. 94 units is many field days.
- **Order.** Each stratum is put in a seeded random order. One **visit schedule** (`visit_order` 1–94) interleaves the
  strata in proportion to their sizes and keeps each stratum's own order, so any prefix of the schedule is a simple
  random sample of every stratum. The realised sample ends at the last unit attempted: n per stratum is the prefix
  length and π = n/N. Units beyond it are `not_reached`; only gaps inside the prefix are non-response.
- **Blinding.** Units carry seeded neutral ids (U01–U94) on the sheet and in QField; no stratum, label year, size or
  weak/tea/grass note is shown, and all outlines sit in one `units` layer. The mapping is in `design.json` and the
  git-ignored outputs.
- **What stays unblinded:** an outline of more than one cell can only be a detection, and the large S1 outlines are
  recognisable as openings; single-cell S2 units look like controls. The S2 image and roads are visible. `design.json`
  is readable in the repository, and if the observer is also the analyst, blinding depends on not opening it. Commit
  `4a4d278` holds the earlier unblinded sample.
- Simple random sampling is used rather than systematic sampling, although the same chapter prefers systematic
  selection for field visits (lines 185–193), because it keeps the prefix property.
- The sample of record is `data/field/design/`. The `design` stage refuses to replace it unless `--resample` is given.

The draw holds 3 weak kept patches (ADR 0029). S2 component sizes: 17 of 1 cell, 2 of 2, 2 of 6, 1 of 7.

Rejected: patches only (no omission estimate); a WorldCover-grass stratum (kept as a note on the sheet); controls
over the whole AOI (non-forest is outside Module A).

## Consequences

- Every unit in each frame has a known, non-zero inclusion probability (same chapter, lines 149–152), inside the access
  zone only. The one below-floor component outside it is `2025-r072c214` (beyond X).
- **Expected precision of the control estimate.** Even with 0 of 25 controls opened in S3a and in S3b, the upper 95 %
  limit of opened non-detected forest is about **916 ha**, 8.7 times all mapped change (104.8 ha, M1.6)
  (`precision` in `design.json`). This sample cannot show that little was missed.
- With n near 22–25, 95 % intervals are roughly ±0.2; M1.11 must report them.
- Non-response (permission, safety) breaks the random-sample property; it is recorded with a reason, flagged and
  bounded (ADR 0038).

## Amendment (proposed, 2026-12-24, M1.11)

The accepted text above is unchanged. ADR 0039 (proposed) would end the realised sample differently: it is schedule
positions 1-43, fixed before the first visit, not the units up to the last one attempted. A unit in those positions
without a counting point is non-response, also at the end of the list, and is never replaced. Units beyond position
43 are `not_reached` and in no estimate, even if visited. This takes effect only if the owner accepts ADR 0039.
