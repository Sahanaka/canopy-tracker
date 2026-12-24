# 0038 — Field verdicts, confusion table and what can be estimated

- **Status:** accepted by the owner on 2026-12-23 (fix-loop verdicts D8 confirmed, including `infrastructure` as a severe opening)
- **Date:** 2026-12-22
- **Task:** M1.9

## Context

M1.11 needs "accuracy against field points". The map shows severe openings only (ADR 0025), labels year y for an
event in y−1 or y (ADR 0024), and searches drop years 2005–2026. Labels are December–November season-years; the field
opening year (observation year − `opened_years_ago`) is a calendar year, so the two can differ by one at the turn of a
year.

## Decision

- **Confirmed severe opening:** `opened = yes` and `removal_type` in {`clearfell`, `burnt`, `landslide`,
  `infrastructure`}, from a
  counting point (ADR 0036). The point nearest the target decides; others are listed.
- Other verdicts: `partial`; `opened_other` (type `other`, `unknown` or blank); `not_opened`;
  `unsure` (ADR 0008 D4b); `outside_period` (field year < 2005 − 1); `after_period` (field year > 2026); neither of
  these two is an omission; `not_visited` (with reason `no_access`, `unsafe`, `not_attempted`, `no_usable_point`);
  `not_reached` (after the last unit attempted in the schedule, ADR 0034). The period years come from the M1.6 run
  summary. A sensitivity row starts the period two years early. `canopy_open_pct` is not used (no class breaks).
- **Rows:** kept non-weak, kept weak, below floor, buffer control, interior control. A second table splits verdicts by
  field `class`.
- **2 × 2 views** (kept against controls; any detection against controls) are labelled "unit counts; do not compute
  accuracy from this table": the strata are sampled at very different rates.
- **Shares** use `confirmed`, `partial` and `not_opened` units (confirmed / those), with Wilson 95 % limits:
  - S1, S2: **share of patches confirmed at their target cell**, an upper bound on per-area user's accuracy;
  - S3a, S3b, weighted by N: **share of non-detected forest found opened (inside the access zone)**. It is not omission
    error, and producer's accuracy cannot be estimated from this design.
  - S2 is reported with and without an opening within 30 m outside the unit. For S3a, which lies next to mapped
    detections by construction, the `opening_nearby` count is only listed ("expected: adjacent to a mapped detection;
    not an omission estimate").
  - A sensitivity row shows the counts with `infrastructure` not confirming.
  - The weighted Wilson limits are **approximate**; the report leads with them, not with a standard error that is zero
    when all units agree.
- **Missing answers:** each share is bounded by counting `opened_other` and non-response as all not confirmed and as
  all confirmed.
- **Year agreement:** strict, field year in [y−1, y]; lenient, one more year either side.
- **Scope:** design-based only for the sampled frames. **No area-weighted (Olofsson) accuracy of the AOI:** units
  outside the zone have zero inclusion probability and targets inside patches are chosen spots.

## Consequences

- M1.11 reports descriptive agreement and within-zone estimates with intervals, and says why.
- Old openings (2005–2011) may be regrown or replanted and end up `unsure`.

## Amendment (proposed, 2026-12-24, M1.11)

The accepted text above is unchanged. ADR 0039 (proposed) would end the realised sample differently: it is schedule
positions 1-43, fixed before the first visit, not the units up to the last one attempted. A unit in those positions
without a counting point is non-response, also at the end of the list, and is never replaced. Units beyond position
43 are `not_reached` and in no estimate, even if visited. This takes effect only if the owner accepts ADR 0039.

It also states what this ADR implies and ADR 0008 D4b does not: a point with `class = unsure` but a clear `opened`
answer counts in the comparison and stays out of class training. `opened = unsure` gives no share.
