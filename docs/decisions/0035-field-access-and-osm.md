# 0035 — Access from OpenStreetMap: eligible ways, distance, zone and snapshot

- **Status:** accepted by the owner on 2026-12-23 (road data from the third-party Overpass instance kept)
- **Date:** 2026-12-22
- **Task:** M1.9

## Context

The roadmap asks for reachable patches, near roads or paths if OpenStreetMap has them. Planetary Computer has no OSM
collection.

## Decision

- **Eligible ways** (`highway`, https://wiki.openstreetmap.org/wiki/Key:highway): motorway, trunk, primary, secondary,
  tertiary, their `_link` forms, unclassified, residential, living_street, service, road, track, path, footway,
  bridleway, steps, cycleway. `access=no` is excluded; `access=private` is kept (permission is asked anyway).
- **Distance:** straight line from the target point to the nearest eligible way, in EPSG:32644. The sheet also shows
  the height difference and the steepest gradient along that line, from the buffered GLO-30 DEM (a surface model,
  sampled every 15 m). Canopy edges in a surface model inflate the steepest gradient. They are information only and
  exclude nothing.
- **Access zone X = 845.1 m**, the largest distance among the 22 kept targets, so every kept patch is inside it.
  S2 and the controls are drawn only within X. X is honest but is hardly a constraint: 99.8 % of the 78028 forest-start
  cells are within it, 92.1 % within 305 m and 85.4 % within 200 m (`design.json`). The one below-floor component
  outside is `2025-r072c214`.

| set (metres) | n | min | p10 | p25 | p50 | p75 | p90 | max |
|---|---|---|---|---|---|---|---|---|
| kept patches | 22 | 5.3 | 13.2 | 35.9 | 65.5 | 170.4 | 305.1 | 845.1 |
| below floor | 136 | 0.3 | 13.9 | 31.5 | 57.6 | 115.9 | 244.9 | > X |

- **Source:** one Overpass query for the AOI envelope plus 1 km, answered by `overpass.private.coffee`, a public
  instance run by a third party (Private.coffee), listed on the OpenStreetMap wiki,
  https://wiki.openstreetmap.org/wiki/Overpass_API ("Private.coffee Overpass Instance"). The main endpoint and Geofabrik
  were unreachable from the build environment. Snapshot: `timestamp_osm_base` 2026-07-28T02:16:18Z, sha256
  `64ecd57274990a7f97a3994c4cf6fd2f7117c8cf7cd2cf6fbfd2c95796262930`, 2332 ways. `outputs/M1.9/osm/meta.json` records
  the retrieval time (2026-12-22T16:40:18Z, taken from the file time) and the HTTP status (not recorded for this fetch;
  new fetches record both).
- **Canonical rebuild** (documented, not run here): take the OSM full-history planet
  (https://planet.openstreetmap.org/planet/full-history/), cut it at `timestamp_osm_base` with
  `osmium time-filter` (https://docs.osmcode.org/osmium/latest/osmium-time-filter.html), then apply the same bbox and
  `highway` filter as the query in `design.json`.
- **OSM data and per-unit OSM values are not committed.** The query result, `road_dist_m`, `road_highway` and the
  GeoPackage stay in the git-ignored `outputs/M1.9/`; the QField `targets` layer, which is exported into `data/field/`,
  holds no OSM value.
- **What in git is OSM-derived** (map data from OpenStreetMap, https://www.openstreetmap.org/copyright, ODbL):
  - `data/field/design/design.json`: `access_x_m`; the `share_forest_start_cells_within_*` figures; N and pi of strata
    S2, S3a and S3b (also each unit's pi); `precision`; which units were eligible (the unit list and
    `s2_outside_zone`); the query, snapshot time and hash;
  - `data/field/design/targets_M1.9.geojson`: no OSM value, but which units it lists depends on OSM;
  - documents: the same figures quoted in ADRs 0034, 0035 and 0037 and the plan, and the aggregate distance table above
    (also in the plan's probe results).
- **ODbL reasoning** (our reading, not legal advice). ODbL 1.0 §6.2 leaves extraction of insubstantial parts free. The
  OSMF guideline treats a one-off extraction of fewer than 100 features as not substantial
  (https://osmfoundation.org/wiki/Licence/Community_Guidelines/Substantial_-_Guideline). The figures listed above are
  aggregates, counts of our own units and a selection of fewer than 100 of our own units; we judge that they extract
  no substantial part of the OSM database. The printed sheet and map images are Produced Works
  (https://osmfoundation.org/wiki/Licence/Community_Guidelines/Produced_Work_-_Guideline) and carry attribution. The
  GeoPackage holds a road extract: it is a database, is not published, and says ODbL in its `roads_osm` layer
  description. Commit `4a4d278` held distance and way type for 94 targets, and later commits one excluded unit's
  distance; they are removed now but remain in history.

Rejected: routing along the network (the off-road leg is the hard part, and it needs a new dependency); distance from
the patch edge (the target is what is walked to).

## Consequences

- A rerun elsewhere may fetch a different snapshot from a public instance. The cached file is the record; the `osm`
  stage does not re-fetch it, and the `design` stage will not silently replace the committed sample.
- Straight-line distance understates walking effort on steep ground, and unmapped estate tracks overstate it.
- The zone is set by one far patch, so it restricts little. Estimates still apply to the zone only.
