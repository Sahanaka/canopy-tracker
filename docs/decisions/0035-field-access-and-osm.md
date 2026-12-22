# 0035 — Access from OpenStreetMap: eligible ways, distance, zone and snapshot

- **Status:** proposed (approved as part of the M1.9 plan; this record awaits review)
- **Date:** 2026-12-22
- **Task:** M1.9

## Context

The roadmap asks for reachable patches, near roads or paths if OpenStreetMap has them. Planetary Computer has no OSM
collection (144 collections checked).

## Decision

- **Eligible ways** (`highway`, https://wiki.openstreetmap.org/wiki/Key:highway): motorway, trunk, primary, secondary,
  tertiary, their `_link` forms, unclassified, residential, living_street, service, road, track, path, footway,
  bridleway, steps, cycleway. `access=no` is excluded; `access=private` is kept (permission is asked anyway).
- **Distance:** straight line from the target point to the nearest eligible way, in EPSG:32644. The sheet also shows
  the height difference and the steepest gradient along that line, from the buffered GLO-30 DEM (a surface model,
  sampled every 15 m). They are information only and exclude nothing.
- **Access zone X = 845.1 m**, the largest distance among the 22 kept targets, so every kept patch is inside it.
  S2 and the controls are drawn only within X. 99.8 % of the 78028 forest-start cells are within it.

| set (metres) | n | min | p10 | p25 | p50 | p75 | p90 | max |
|---|---|---|---|---|---|---|---|---|
| kept patches | 22 | 5.3 | 13.2 | 35.9 | 65.5 | 170.4 | 305.1 | 845.1 |
| below floor | 136 | 0.3 | 13.9 | 31.5 | 57.6 | 115.9 | 244.9 | 900.0 |

- **Source:** one Overpass query for the AOI envelope plus 1 km. The snapshot used has `timestamp_osm_base`
  2026-07-28T02:16:18Z, sha256 `64ecd57274990a7f97a3994c4cf6fd2f7117c8cf7cd2cf6fbfd2c95796262930`, 2332 ways, from
  `overpass.private.coffee`. The main endpoint and Geofabrik were unreachable from the build environment.
- **OSM data is not committed.** It stays in the git-ignored `outputs/M1.9/osm/`. The committed sample holds each
  target's distance and way type only, with attribution ("Map data from OpenStreetMap",
  https://www.openstreetmap.org/copyright, Open Database License). The repository has no licence file, so publishing
  an OSM derivative is avoided.

Rejected: routing along the network (the off-road leg is the hard part, and it needs a new dependency); distance from
the patch edge (the target is what is walked to).

## Consequences

- A rerun elsewhere may fetch a different snapshot. The mirror served two different ones on the same day
  (2026-05-31 and 2026-07-28, same way counts in the two), and an attic `[date:]` query failed there. The cached file
  is the record; the `design` stage will not silently replace the committed sample.
- Straight-line distance understates walking effort on steep ground, and unmapped estate tracks overstate it.
- The zone is set by one far patch, so it restricts little. Estimates still apply to the zone only.
