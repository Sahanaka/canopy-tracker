# 0039 — Milestone 1 write-up: stopping point, comparison time, figures and number tracing

- **Status:** proposed (the owner approved D1a to D4a of docs/plans/M1.11.md on 2026-12-24)
- **Date:** 2026-12-24
- **Task:** M1.11

## Context

`docs/milestone-1.md` has to report agreement with field points, but no field visit has been made. The roadmap asks
for "at least 10 patches checked" (M1.10) and does not say how many of the 94 sampled units that takes (ADR 0034).
The comparison report (ADR 0038) ties units to mapped patches, so reading it unblinds the observer. The page must
hold no number a reader cannot trace.

## Decision

1. **Planned stop (D1a).** The approved "about 43 units" is read as exactly this: the realised sample is schedule
   positions 1-43 (ADR 0034 order), fixed before the first visit and not changed after any result is seen.
   - A unit in positions 1-43 that cannot be reached or gives no counting point is non-response (`no_access`,
     `unsafe`, `not_attempted`, `no_usable_point`). It is never replaced and does not move the stop.
   - If the visits end before position 43, the untouched remainder is non-response too.
   - Units beyond position 43 are in no estimate. Visits there are listed separately and counted.
   - **This changes how ADR 0034 and ADR 0038 end the sample** (there: at the last unit attempted), pending the
     owner's acceptance. Their accepted text is unchanged; each carries a proposed amendment.
   - n per stratum is its number of units in positions 1-43, answered or not, and π = n/N. This replaces the π column
     of ADR 0034, which is for all 94 units; the kept patches are then a sample, not a census.
   - The code holds the stop in one constant, `highland.field.PLANNED_STOP`.

   By proportion (43 of 94) the 43 units are expected to hold about 10 kept patches, and 11 or 12 units in each control
   stratum (25 of 94 each). These are expectations from the stratum sizes, not counts from the schedule. The upper
   95 % limit of opened non-detected forest after the first 43 units, if every visited control gives a usable answer
   and none is opened, is about 1,800 or 1,700 ha (11 or 12 controls per stratum, `highland.field.zone_precision`),
   against about 916 ha with all 25 (ADR 0034). Missing answers make it larger.
2. **One comparison (D2a).** `python -m highland.field_run compare --visits-finished` is run once, after the owner says
   the visits are finished. `compare` refuses to run without the flag. Between trips the files are only validated and
   the points counted. Plots of the points over the map and a viewer layer also wait until then.
3. **Comparison output.** `compare` keeps the Markdown report and `confusion.csv` and also writes
   `field_results.json`: unrounded aggregates with no id and no coordinate, and the sha256 of the inputs (private-land
   files as one combined hash). Apart from the end of the sample (Decision 1), no rule of ADR 0038 changes. It
   includes the verdict by field class; with private-land points, small counts there need a disclosure check before
   the file is committed.
4. **Figures (D3a).** Now: two figures without locations (clear observations per season-year; estimated
   false-discovery rate against the threshold). After the visits: the 2D patch map and the kept area per label year.
   No 3D figure; the page links the viewer. Figures are PNG, at most 500 KB each and 1.5 MB together. These limits are
   choices (the pre-commit limit is 5 MB per file).
5. **Publication (D4a).** The draft is merged now, headed "Draft: not yet checked in the field". M1.11 stays unticked.
6. **Number tracing.** Each number on the page is followed by an invisible marker naming its entry in
   `docs/milestone-1/numbers.json`: the printed text, the source (output file and field, the field design's
   aggregates, a computation on them, or a quoted sentence of an ADR) and the source's sha256.
   `python -m highland.milestone check` recomputes the file entries where `outputs/` exists; CI checks the page against
   `numbers.json` and the ADR quotes and recomputes the field design entries, which need no outputs. Identifiers (ADR, sensor and task numbers, DOIs) and the quoted licence notices
   carry no marker.
7. **`unsure` answers.** This narrows ADR 0008 D4b: a point with `class = unsure` but a clear `opened` answer counts in
   the comparison, because cleared ground is often hard to classify and dropping it would hide real openings. It
   stays out of class training. `opened = unsure` gives no share. The code already works this way (ADR 0038).
8. **Blinding.** Until the visits are finished the page, `numbers.json` and the figures hold no unit, patch or control
   id, no coordinate, no map, and no size or area tied to a label year (ADR 0034).

## Consequences

- Stopping after 43 units roughly halves the field days and widens the control limits.
- **Fewer than 10 kept patches checked** ("checked" means the unit has a counting point): the proposed default is not
  to extend. The shortfall is reported and M1.10's criterion stays unmet. Nobody counts them before the
  comparison; its table gives the number. No visit is added to the sample afterwards. Considered instead: a fixed new end position, decided now and triggered only by
  the number of answers, never by what they say; it is not proposed.
- The private-land points are never committed, so a stranger may not reproduce the field table exactly.
- Outputs that are rebuilt with other values make `check` fail until `numbers.json` and the page are updated.
