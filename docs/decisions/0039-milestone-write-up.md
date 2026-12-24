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

1. **Stopping point (D1a).** The visits stop after about 43 units of the visit schedule (ADR 0034), taken in its order.
   This ADR reads the approved "about 43" as the first 43 units. It is fixed before the first visit and is not changed
   after any result is seen.
   By proportion (43 of 94) the 43 units are expected to hold about 10 kept patches, and 11 or 12 units in each control
   stratum (25 of 94 each). These are expectations from the stratum sizes, not counts from the schedule. With 11 or 12
   controls per stratum and none opened, the upper 95 % limit of opened non-detected forest is about 1,800 or 1,700 ha
   (`highland.field.zone_precision`), against about 916 ha with all 25 (ADR 0034).
2. **One comparison (D2a).** `python -m highland.field_run compare --visits-finished` is run once, after the owner says
   the visits are finished. `compare` refuses to run without the flag. Between trips the files are only validated and
   the points counted. Plots of the points over the map and a viewer layer also wait until then.
3. **Comparison output.** `compare` keeps the Markdown report and `confusion.csv` and also writes
   `field_results.json`: unrounded aggregates with no id and no coordinate, and the sha256 of the inputs (private-land
   files as one combined hash). No rule of ADR 0038 changes.
4. **Figures (D3a).** Now: two figures without locations (clear observations per season-year; estimated
   false-discovery rate against the threshold). After the visits: the 2D patch map and the kept area per label year.
   No 3D figure; the page links the viewer. Figures are PNG, at most 500 KB each and 1.5 MB together. These limits are
   choices (the pre-commit limit is 5 MB per file).
5. **Publication (D4a).** The draft is merged now, headed "Draft: not yet checked in the field". M1.11 stays unticked.
6. **Number tracing.** Each number on the page is followed by an invisible marker naming its entry in
   `docs/milestone-1/numbers.json`: the printed text, the source (output file and field, the field design's
   aggregates, a computation on them, or a quoted sentence of an ADR) and the source's sha256.
   `python -m highland.milestone check` recomputes the entries where `outputs/` exists; CI checks the page against
   `numbers.json` and the ADR quotes. Identifiers (ADR, sensor and task numbers, DOIs) and the quoted licence notices
   carry no marker.
7. **Blinding.** Until the visits are finished the page, `numbers.json` and the figures hold no unit, patch or control
   id, no coordinate, no map, and no size or area tied to a label year (ADR 0034).

## Consequences

- Stopping at about 43 units roughly halves the field days and widens the control limits.
- If the first 43 units give fewer than 10 checked patches (access, safety), M1.10's criterion is not met. Whether to
  go on is then the owner's call, to be written down before going on and before the comparison is run.
- The private-land points are never committed, so a stranger may not reproduce the field table exactly.
- Outputs that are rebuilt with other values make `check` fail until `numbers.json` and the page are updated.
