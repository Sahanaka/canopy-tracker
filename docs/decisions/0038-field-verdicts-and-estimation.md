# 0038 — Field verdicts, confusion table and what can be estimated

- **Status:** proposed (approved as part of the M1.9 plan; this record awaits review)
- **Date:** 2026-12-22
- **Task:** M1.9

## Context

M1.11 needs "accuracy against field points". The map shows severe openings only (ADR 0025), labels year y for an
event in y−1 or y (ADR 0024), and searches drop years 2005–2026.

## Decision

- **Confirmed severe opening:** `opened = yes` and `removal_type` in {`clearfell`, `burnt`, `landslide`}, from a
  counting point (ADR 0036). The point nearest the target decides; others are listed.
- Other verdicts: `partial`; `opened_other` (type `other`, `unknown` or blank); `not_opened`; `unsure` (ADR 0008
  D4b); `outside_period` (observed year − `opened_years_ago` < 2005; not an omission); `not_visited` (with reason
  `no_access`, `unsafe`, `not_attempted`, `no_usable_point`). `canopy_open_pct` is not used (no class breaks).
- **Rows:** kept non-weak, kept weak, below floor, buffer control, interior control. A second table splits verdicts by
  field `class`.
- **2 × 2 views** (kept against controls; any detection against controls) and the **shares** use only `confirmed`,
  `partial` and `not_opened` units; the share is confirmed / those, with a Wilson 95 % interval. `partial` is not
  counted as omission. `opened_other` is left out rather than guessed.
- **Year agreement:** strict, field year in [y−1, y]; lenient, one more year either side.
- **Scope:** shares for S1 and S2 are design-based for those patch frames (S1 is a census; its interval is for
  reference). Omission inside the access zone is S3a and S3b weighted by N, with the stratified standard error and,
  as conservative bounds, the same weighting of the Wilson limits. **No area-weighted (Olofsson) accuracy of the
  AOI:** units outside the zone have zero inclusion probability and targets inside patches are chosen spots.

## Consequences

- M1.11 reports descriptive agreement and within-zone estimates with intervals, and says why.
- Old openings (2005–2011) may be regrown or replanted and end up `unsure`.
