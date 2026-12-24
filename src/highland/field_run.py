"""Scripted M1.9 run: field sample, QField bundle, sheet and comparison (outputs/M1.9/).

`python -m highland.field_run [STAGE ...] [--force] [--refresh-osm] [--resample]`
Stages: osm (network), design, bundle, sheet, readme (the default, in that order) and compare
(after the field trip). `--force` recomputes every stage but keeps the cached OSM snapshot;
`--refresh-osm` downloads a new one; `--resample` allows the committed sample in
data/field/design/ to change.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from highland import disturbance_run as dr
from highland import field as F
from highland import patches as P
from highland.aoi import WORK_CRS, load_aoi, to_utm
from highland.patches_run import stage
from highland.viewer import below_floor

log = logging.getLogger(__name__)

SCHEMA = 2
ENDPOINTS: tuple[str, ...] = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)
ATTEMPTS = (1, 8)  # tries per endpoint: the mirror often answers with a transient server error
RETRY_S = 45.0
BBOX_BUFFER_M = 1000.0  # ADR 0035
USER_AGENT = "highland-canopy"
OSM_FILES = ("osm/overpass.json", "osm/roads.geojson", "osm/meta.json")
STAGES = ("osm", "design", "bundle", "sheet", "readme")
BASEMAP_STEM = "s2_2026_SWM"  # ADR 0031 window
TEMPLATE = Path("docs/field/qfield/highland_field.qgz")  # built in QGIS by the owner (ADR 0037)
# columns of the committed sample: neutral ids and coordinates from our own outputs, nothing from
# OpenStreetMap; the mapping to map ids and strata is in design.json
COMMITTED_COLUMNS = ("target_id", "visit_order", "x", "y", "lon", "lat", "edge_margin_m")
ATTRIBUTION = (
    "Derived from map data from OpenStreetMap (https://www.openstreetmap.org/copyright), "
    "available under the Open Database License: access_x_m; share_forest_start_cells_within_*; "
    "N and pi of strata S2, S3a and S3b (also units[].pi); precision; which units were eligible "
    "(s2_outside_zone, units); and the osm query, snapshot time and hash."
)
ZONE_DISTANCES_M = (200.0, 305.1)  # context for X: round 200 m and the kept-target p90


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(obj, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8"
    )


def query_bbox(aoi: gpd.GeoDataFrame, buffer_m: float = BBOX_BUFFER_M) -> list[float]:
    """Return (w, s, e, n) degrees of the AOI envelope grown by `buffer_m` metres."""
    box = to_utm(aoi).geometry.iloc[0].envelope.buffer(buffer_m).envelope
    return [float(v) for v in gpd.GeoSeries([box], crs=WORK_CRS).to_crs(4326).total_bounds]


def fetch_overpass(
    query: str,
    endpoints: Sequence[str] = ENDPOINTS,
    attempts: Sequence[int] = ATTEMPTS,
    wait_s: float = RETRY_S,
) -> tuple[bytes, str, int]:
    """Return (response bytes, endpoint, HTTP status) of an Overpass query, trying each endpoint."""
    import requests

    errors = []
    for url, tries in zip(endpoints, attempts, strict=True):
        for i in range(tries):
            try:
                r = requests.post(
                    url, data={"data": query}, headers={"User-Agent": USER_AGENT}, timeout=240
                )
                r.raise_for_status()
                F.parse_overpass(r.json())  # a 200 can still carry a server error
                return r.content, url, r.status_code
            except (requests.RequestException, ValueError, KeyError) as exc:
                errors.append(f"{url}: {type(exc).__name__}")
                log.warning("Overpass %s, try %d failed: %s", url, i + 1, type(exc).__name__)
                if i + 1 < tries:
                    time.sleep(wait_s)
    raise RuntimeError("no Overpass endpoint answered: " + "; ".join(errors))


def osm_stage(out: Path, query: str, overwrite: bool = False) -> dict[str, Any]:
    """Download the highway ways and write osm/overpass.json, roads.geojson and meta.json."""
    from highland.io import write_geojson

    if (out / "osm" / "overpass.json").exists() and not overwrite:
        raise RuntimeError("osm/overpass.json exists; only --refresh-osm may replace it")
    body, url, status = fetch_overpass(query)
    retrieved = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    js = json.loads(body)
    roads = F.parse_overpass(js)
    d = out / "osm"
    d.mkdir(parents=True, exist_ok=True)
    (d / "overpass.json").write_bytes(body)
    write_geojson(roads, d / "roads.geojson", precision=7)
    meta = {
        "endpoint": url,
        "retrieved_utc": retrieved,
        "http_status": status,
        "query": query,
        "timestamp_osm_base": js["osm3s"]["timestamp_osm_base"],
        "sha256": hashlib.sha256(body).hexdigest(),
        "bytes": len(body),
        "n_ways": len(roads),
        "highway_counts": {str(k): int(v) for k, v in roads.highway.value_counts().items()},
        "licence": "ODbL 1.0; map data from OpenStreetMap, https://www.openstreetmap.org/copyright",
    }
    _write_json(d / "meta.json", meta)
    return meta


def osm_cached(out: Path, query: str) -> bool:
    """Return True if overpass.json matches the query and the sha256 recorded in meta.json."""
    raw, meta_path = out / "osm" / "overpass.json", out / "osm" / "meta.json"
    if not (raw.exists() and meta_path.exists()):
        return False
    meta = json.loads(meta_path.read_text())
    return meta.get("query") == query and meta.get("sha256") == _sha(raw)


def backfill_meta(out: Path) -> None:
    """Add retrieval time and status to a meta.json written before they were recorded."""
    path = out / "osm" / "meta.json"
    meta = json.loads(path.read_text())
    if "retrieved_utc" in meta:
        return
    mtime = (out / "osm" / "overpass.json").stat().st_mtime
    meta["retrieved_utc"] = datetime.fromtimestamp(mtime, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta["retrieved_utc_source"] = "modification time of overpass.json"
    meta["http_status"] = None
    meta["http_status_note"] = "not recorded; the response passed requests' raise_for_status"
    _write_json(path, meta)


def load_roads(out: Path) -> gpd.GeoDataFrame:
    """Return the cached OSM ways (EPSG:4326)."""
    return F.parse_overpass(json.loads((out / "osm" / "overpass.json").read_text()))


def patch_units(root: Path) -> tuple[gpd.GeoDataFrame, dict[str, Any]]:
    """Return every M1.7 component (EPSG:32644) with its target point, and the grid context."""
    m16, m17 = root / "outputs" / "M1.6", root / "outputs" / "M1.7"
    year = dr.read_bands(m16 / "disturbance_year.tif")[0][0].astype(np.uint16)
    bands, names, transform = dr.read_bands(m16 / "forest_start.tif")
    mask = bands[names["forest_start"]] > 0
    table = pd.read_csv(m17 / "patches.csv")
    labels = P.label_patches(year, 8, "year")
    pid = P.anchor_pid(labels)
    deep = P.deepest_cell(pid)
    low = below_floor(year, transform, WORK_CRS, table)
    kept = gpd.read_file(m17 / "patches.geojson").to_crs(WORK_CRS)
    polys = dict(zip(low.pid.astype(int), low.geometry, strict=True))
    for r in kept.itertuples():
        # the committed geojson is rounded to 1e-6 deg; take the exact cell outline instead
        polys[int(r.pid)] = P.vectorise(
            np.where(pid == r.pid, pid, 0).astype(np.uint32), transform, WORK_CRS
        ).geometry.iloc[0]
    rows = []
    for r in table.itertuples():
        row, col = deep[int(r.pid)]
        rows.append(
            {
                "unit_id": r.patch_id,
                "year": int(r.year),
                "n_cells": int(r.n_cells),
                "kept": bool(r.kept),
                "x": transform.c + (col + 0.5) * transform.a,
                "y": transform.f + (row + 0.5) * transform.e,
            }
        )
    units = gpd.GeoDataFrame(rows, geometry=[polys[int(p)] for p in table.pid], crs=WORK_CRS)
    units["year"] = units.year.astype("Int16")
    lonlat = gpd.GeoSeries(shapely.points(units.x, units.y), crs=WORK_CRS).to_crs(4326)
    off = max(np.abs(lonlat.x - table.lon).max(), np.abs(lonlat.y - table.lat).max())
    if off > 2e-6:
        raise RuntimeError(f"target points differ from patches.csv by {off:.2e} deg")
    return units, {"detected": year > 0, "mask": mask, "transform": transform}


def design_inputs(root: Path) -> dict[str, str]:
    """Return the sha256 of the files the sample depends on."""
    files = (
        "outputs/M1.6/disturbance_year.tif",
        "outputs/M1.6/forest_start.tif",
        "outputs/M1.7/patches.csv",
        "outputs/M1.8/dem_glo30_buffered.tif",
    )
    return {f: _sha(root / f) for f in files}


def _profiles(targets: gpd.GeoDataFrame, units: gpd.GeoDataFrame, root: Path) -> pd.DataFrame:
    dem, names, transform = dr.read_bands(root / "outputs" / "M1.8" / "dem_glo30_buffered.tif")
    z = dem[names["elevation_m"]]
    rows = [
        F.access_profile((r.x, r.y), (r.road_x, r.road_y), z, transform) for r in units.itertuples()
    ]
    return pd.DataFrame(rows, index=targets.index)


def design_units(design: dict[str, Any]) -> pd.DataFrame:
    """Return the id mapping of design.json (one row per neutral target_id)."""
    rows = [{"target_id": k} | v for k, v in design.get("units", {}).items()]
    out = pd.DataFrame(rows)
    if len(out):
        out["year"] = out.year.astype("Int16")
    return out


def _same_sample(design: dict[str, Any], targets: pd.DataFrame) -> bool:
    old = design_units(design)
    if old.empty:
        return False
    cols = ["target_id", "real_id", "stratum", "stratum_order", "visit_order"]
    a = old[cols].sort_values("target_id").astype(str).to_numpy()
    return np.array_equal(a, targets[cols].sort_values("target_id").astype(str).to_numpy())


def design_stage(out: Path, root: Path, resample: bool = False) -> dict[str, Any]:
    """Draw the sample; write design/ under `out` and the committed copy in data/field/design/."""
    from highland.io import write_geojson

    aoi = load_aoi()
    roads = load_roads(out)
    meta = json.loads((out / "osm" / "meta.json").read_text())
    units, grid = patch_units(root)
    aoi_utm = to_utm(aoi).geometry.iloc[0]
    pops, x_max = F.populations(
        units, grid["detected"], grid["mask"], grid["transform"], aoi_utm, roads
    )
    sample = F.draw_all(pops)
    plain = F.target_points(sample)
    plain = plain.join(_profiles(plain, sample, root))
    targets = F.assign_blind_ids(plain)

    committed = root / "data" / "field" / "design"
    have = committed / "design.json"
    if have.exists() and not resample and not _same_sample(json.loads(have.read_text()), targets):
        raise RuntimeError(
            f"the new sample differs from {have}. If the trip has not started, rerun with "
            "--resample; otherwise keep the committed sample (restore the same OSM snapshot)."
        )

    d = out / "design"
    d.mkdir(parents=True, exist_ok=True)
    write_geojson(targets, d / "targets.geojson")
    neutral = dict(zip(targets.real_id, targets.target_id, strict=True))
    outlines = sample[["unit_id", "stratum", "year", "n_cells", "weak", "geometry"]].copy()
    outlines = outlines.rename(columns={"unit_id": "real_id"})
    outlines.insert(0, "unit_id", outlines.real_id.map(neutral))
    write_geojson(outlines.sort_values("unit_id"), d / "units.geojson")
    F.gps_rejection_table().to_csv(d / "gps_rejection.csv", index=False, float_format="%.4f")

    # access distances of every component, and of every forest-start cell (share inside X)
    all_pts = gpd.GeoSeries(shapely.points(units.x, units.y), crs=WORK_CRS)
    dist = units[["unit_id", "kept"]].join(F.road_distance(all_pts, roads))
    dist[["unit_id", "kept", "road_dist_m", "road_highway"]].to_csv(
        d / "component_distances.csv", index=False
    )
    r, c = np.nonzero(grid["mask"])
    tr = grid["transform"]
    cells = gpd.GeoSeries(
        shapely.points(tr.c + (c + 0.5) * tr.a, tr.f + (r + 0.5) * tr.e), crs=WORK_CRS
    )
    cell_dist = F.road_distance(cells, roads).road_dist_m
    strata = {
        k: {
            "label": F.STRATUM_LABELS[k],
            "N": len(pops[k]),
            "n": int((sample.stratum == k).sum()),
            "pi": float((sample.stratum == k).sum() / len(pops[k])),
        }
        for k in F.STRATA
    }
    final = json.loads((root / "outputs" / "M1.6" / "run_summary.json").read_text())["final"]
    mapping = {
        t.target_id: {
            "real_id": t.real_id,
            "stratum": t.stratum,
            "year": None if pd.isna(t.year) else int(t.year),
            "weak": bool(t.weak),
            "pi": float(t.pi),
            "stratum_order": int(t.stratum_order),
            "visit_order": int(t.visit_order),
        }
        for t in targets.itertuples()
    }
    outside = units[~units.kept.astype(bool) & ~units.unit_id.isin(pops["S2"].unit_id)]
    design = {
        "schema": SCHEMA,
        "task": "M1.9",
        "seed": F.SEED,
        "access_x_m": round(x_max, 1),
        "share_forest_start_cells_within_x": float((cell_dist <= x_max).mean()),
        **{
            f"share_forest_start_cells_within_{v:g}m": float((cell_dist <= v).mean())
            for v in ZONE_DISTANCES_M
        },
        "s2_outside_zone": sorted(outside.unit_id),  # distances: component_distances.csv
        "n_forest_start_cells": int(grid["mask"].sum()),
        "strata": strata,
        "n_components": {"kept": int(units.kept.sum()), "below_floor": int((~units.kept).sum())},
        "first_drop_year": final["first_drop_year"],
        "last_drop_year": max(int(y) for y in final["year_histogram"]),
        "precision": F.zone_precision(
            {k: v["N"] for k, v in strata.items()},
            {k: v["n"] for k, v in strata.items()},
            final["area_ha"],
        ),
        "osm": {k: meta[k] for k in ("endpoint", "timestamp_osm_base", "sha256", "query")},
        "inputs_sha256": design_inputs(root),
        "units": mapping,
        "attribution": ATTRIBUTION,
    }
    _write_json(d / "design.json", design)

    committed.mkdir(parents=True, exist_ok=True)
    write_geojson(targets[[*COMMITTED_COLUMNS, "geometry"]], committed / "targets_M1.9.geojson")
    _write_json(have, design)
    return design


def display_basemap(root: Path) -> tuple[np.ndarray, Any]:
    """Return ((3, y, x) uint8 SWM 2026 S2 + hillshade, transform) on the 10 m grid (EPSG:32644)."""
    from rasterio.enums import Resampling
    from rasterio.warp import reproject

    from highland import terrain as T
    from highland.inventory import aoi_inside_mask
    from highland.viewer import STRETCH_MIN_OBS, _geobox, stretch_limits

    m18 = root / "outputs" / "M1.8"
    bands, names, transform = dr.read_bands(m18 / "s2" / f"{BASEMAP_STEM}_reflectance.tif")
    rgb = np.stack([bands[names[b]] for b in ("red", "green", "blue")])
    obs, onames, _ = dr.read_bands(m18 / "s2" / f"{BASEMAP_STEM}_obs.tif")
    n_obs = obs[onames["n_obs"]]
    inside = aoi_inside_mask(load_aoi(), _geobox(n_obs.shape, transform, WORK_CRS))
    lo, hi = stretch_limits(rgb, inside & (n_obs >= STRETCH_MIN_OBS))
    dem, dnames, dtr = dr.read_bands(m18 / "dem_glo30_buffered.tif")
    hs = T.hillshade(dem[dnames["elevation_m"]], 30.0).astype(np.float32)
    hs[[0, -1], :] = np.nan
    hs[:, [0, -1]] = np.nan
    shade = np.full(n_obs.shape, np.nan, np.float32)
    reproject(
        hs,
        shade,
        src_transform=dtr,
        src_crs=WORK_CRS,
        src_nodata=np.nan,
        dst_transform=transform,
        dst_crs=WORK_CRS,
        dst_nodata=np.nan,
        resampling=Resampling.bilinear,
    )
    return F.basemap_rgb(rgb, lo, hi, shade), transform


def load_design(out: Path) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame, dict[str, Any]]:
    """Return (targets, sampled unit polygons, design.json) written by the design stage."""
    d = out / "design"
    targets = gpd.read_file(d / "targets.geojson")
    units = gpd.read_file(d / "units.geojson")
    return targets, units, json.loads((d / "design.json").read_text())


def bundle_stage(out: Path, root: Path) -> dict[str, Any]:
    """Write qfield/: the GeoPackage, the basemap GeoTIFF and the project template if committed."""
    from highland.io import write_cog
    from highland.viewer import DEM_LIABILITY, DEM_NOTICE

    targets, units, design = load_design(out)
    aoi = load_aoi()
    roads = F.eligible_ways(load_roads(out))
    layers = {
        # neutral ids only: nothing here says which units the map flags (ADR 0034)
        "targets": F.targets_layer(targets),
        "units": units.sort_values("unit_id")[["unit_id", "geometry"]].rename(
            columns={"unit_id": "target_id"}
        ),
        "aoi": aoi[["geometry"]],
        "roads_osm": roads,
    }
    dest = out / "qfield"
    path = F.write_qfield_bundle(dest, layers, design["osm"]["timestamp_osm_base"])
    img, transform = display_basemap(root)
    base = dest / f"basemap_{BASEMAP_STEM}.tif"
    year = BASEMAP_STEM.split("_")[1]
    write_cog(
        img,
        base,
        transform,
        WORK_CRS,
        0,
        descriptions=["red", "green", "blue"],
        tags={
            "note": f"display only; Contains modified Copernicus Sentinel data {year}; "
            f"{DEM_NOTICE} {DEM_LIABILITY}"
        },
    )
    template = root / TEMPLATE
    copied = None
    if template.exists():
        copied = dest / template.name
        copied.write_bytes(template.read_bytes())
    return {
        "gpkg_bytes": path.stat().st_size,
        "basemap_bytes": base.stat().st_size,
        "template": copied is not None,
        "layers": {k: len(v) for k, v in layers.items()},
    }


def sheet_stage(out: Path, root: Path) -> dict[str, Any]:
    """Write sheet/index.html and sheet/maps/*.png."""
    targets, units, design = load_design(out)
    bounds = to_utm(load_aoi()).total_bounds
    intro = (
        f"{len(targets)} units, access cut-off {design['access_x_m']:.0f} m from a mapped road or "
        f"path (OpenStreetMap snapshot {design['osm']['timestamp_osm_base']}). Heights and slopes "
        "come from a surface model that includes the canopy."
    )
    path = F.render_sheet(
        targets, units, load_roads(out), display_basemap(root), bounds, out / "sheet", intro
    )
    maps = list((out / "sheet" / "maps").glob("*.png"))
    return {
        "html_bytes": path.stat().st_size,
        "n_maps": len(maps),
        "maps_bytes": sum(m.stat().st_size for m in maps),
        "n_units": len(targets),
    }


def sample_polygons(root: Path, targets: pd.DataFrame) -> gpd.GeoDataFrame:
    """Return the unit polygons (EPSG:32644) of the targets from M1.6/M1.7 alone (no OSM data)."""
    units, grid = patch_units(root)
    polys = dict(zip(units.unit_id, units.geometry, strict=True))
    tr = grid["transform"]
    geoms = []
    for uid in targets.real_id:
        if uid.startswith("ctl-"):
            row, col = int(uid[5:8]), int(uid[9:12])
            x0, y0 = tr.c + col * tr.a, tr.f + row * tr.e
            geoms.append(shapely.box(x0, y0 + tr.e, x0 + tr.a, y0))
        else:
            geoms.append(polys[uid])
    return gpd.GeoDataFrame({"unit_id": list(targets.target_id)}, geometry=geoms, crs=WORK_CRS)


def committed_targets(design_dir: Path, design: dict[str, Any]) -> pd.DataFrame:
    """Join the committed target coordinates with the id mapping of design.json."""
    points = gpd.read_file(design_dir / "targets_M1.9.geojson")
    mapping = design_units(design).drop(columns="visit_order")
    return pd.DataFrame(points.drop(columns="geometry")).merge(
        mapping, on="target_id", validate="1:1"
    )


def _input_hashes(root: Path, files: Sequence[Path]) -> dict[str, Any]:
    """Return the sha256 of the comparison inputs; private files only as one combined hash."""
    field_dir = root / "data" / "field"
    private = [f for f in files if f.parent.name == "private"]
    design_dir = field_dir / "design"
    others = [design_dir / "design.json", design_dir / "targets_M1.9.geojson"]
    others += sorted(design_dir.glob("visits_*.geojson"))[-1:]
    others.append(root / "outputs" / "M1.7" / "patches.csv")
    combined = hashlib.sha256("".join(sorted(_sha(f) for f in private)).encode()).hexdigest()
    return {
        "files": {
            f.relative_to(root).as_posix(): _sha(f) for f in [*files, *others] if f not in private
        },
        "private_files": len(private),
        "private_sha256": combined if private else None,
    }


def compare_stage(out: Path, root: Path, visits_finished: bool = False) -> dict[str, Any]:
    """Write field_check_<date>.md, confusion.csv and field_results.json (counts, shares 0-1).

    Refuses unless `visits_finished`: the report ties units to patches, which unblinds whoever
    reads it (ADR 0039).
    """
    from highland.io import load_field_points

    if not visits_finished:
        log.error(
            "compare not run: it unblinds the observer. Run it once, after all visits, with "
            "--visits-finished (ADR 0039)."
        )
        return {"status": "visits_not_finished"}
    try:
        files = _field_files(root / "data" / "field")
        points = load_field_points(files)
    except FileNotFoundError:
        log.warning("no field files in %s yet (see docs/field/form.md)", root / "data" / "field")
        return {"status": "no_field_files"}
    if points.empty:
        return {"status": "no_field_files"}
    design_dir = root / "data" / "field" / "design"
    design = json.loads((design_dir / "design.json").read_text())
    targets = committed_targets(design_dir, design)
    exports = sorted(design_dir.glob("visits_*.geojson"))
    visits = gpd.read_file(exports[-1]) if exports else None
    patches = pd.read_csv(root / "outputs" / "M1.7" / "patches.csv")
    caveats = F.unit_caveats(patches, targets.real_id)
    args = (
        points,
        targets,
        sample_polygons(root, targets),
        list(patches.patch_id),
        {k: v["N"] for k, v in design["strata"].items()},
        design["first_drop_year"],
        design["last_drop_year"],
        visits,
    )
    report, table = F.compare_report(
        *args,
        dict(zip(targets.target_id, caveats, strict=True)),
        planned_stop=F.PLANNED_STOP,
    )
    results = F.compare_results(*args, planned_stop=F.PLANNED_STOP)
    results |= {"inputs_sha256": _input_hashes(root, files)}
    out.mkdir(parents=True, exist_ok=True)
    day = points.observed_at.max().tz_convert("Asia/Colombo").date()
    path = out / f"field_check_{day}.md"
    path.write_text(report, encoding="utf-8")
    table.to_csv(out / "confusion.csv")
    _write_json(out / "field_results.json", results)
    return {"status": "ok", "report": str(path), "n_points": len(points)}


def _field_files(field_dir: Path) -> list[Path]:
    files = sorted(field_dir.glob("*.geojson")) + sorted((field_dir / "private").glob("*.geojson"))
    if not files:
        raise FileNotFoundError(field_dir)
    return files


README = """# outputs/M1.9: field-check sheet

Produced by `python -m highland.field_run` (stages osm, design, bundle, sheet, readme; cached in
`meta/`; `--force` recomputes and keeps the OSM snapshot). Inputs: outputs/M1.6, M1.7, M1.8.
All files here are git-ignored. The committed sample is in `data/field/design/`.

| path | what |
|---|---|
| `osm/` (`overpass.json`, `roads.geojson`, `meta.json`) | OSM ways ({osm_time}) |
| `design/` | targets and unit polygons: {n_units} units, seed {seed} |
| `design/component_distances.csv` | distance (m) from every M1.7 component to a way |
| `design/gps_rejection.csv` | probability that a fix at the target is rejected (ADR 0036) |
| `qfield/highland_field.gpkg` | QField layers, empty observation layers and default forms |
| `qfield/basemap_s2_2026_SWM.tif` | display basemap: S2 SWM 2026 true colour with hillshade |
| `sheet/index.html` | printable sheet (print to PDF, A4) |
| `field_check_<date>.md`, `confusion.csv` | after all visits (`compare --visits-finished`) |
| `field_results.json` | the same comparison, aggregates only |

Visit the units in schedule order and stop after number {stop} (ADR 0039, proposed).

OSM answered by {endpoint}.
Access cut-off: {x} m (straight line); {share:.1%} of forest-start cells lie inside it.

| stratum | frame N | drawn n |
|---|---|---|
{rows}

Data and licences: map data from OpenStreetMap (https://www.openstreetmap.org/copyright), Open
Database License. OSM-derived here: `osm/`; the `roads_osm` layer of the GeoPackage; the roads and
access distances on the sheet; `road_dist_m` and `road_highway` in `design/targets.geojson`;
`design/component_distances.csv`; `design.json` and `run_summary.json` (next sentence). The QField
`targets` layer holds no OSM value. In git (`data/field/design/design.json`): `access_x_m`, the
forest shares within a distance, N and pi of S2, S3a and S3b, `precision`, which units were
eligible, and the query, snapshot time and hash. Contains modified Copernicus Sentinel data 2026.
{dem}
`meta/*.json` record run times and memory, so they differ between reruns.
Environment: {env}.
"""


def readme_stage(out: Path) -> dict[str, Any]:
    """Write README.md, run_summary.json and the environment export."""
    from highland.patches_run import export_environment
    from highland.viewer import DEM_LIABILITY, DEM_NOTICE

    _, _, design = load_design(out)
    meta = json.loads((out / "osm" / "meta.json").read_text())
    results = {
        name: json.loads((out / "meta" / f"{name}.json").read_text())["result"]
        for name in ("bundle", "sheet")
        if (out / "meta" / f"{name}.json").exists()
    }
    env = export_environment(out / "environment.explicit.txt")
    rows = "\n".join(
        f"| {k} {v['label']} | {v['N']} | {v['n']} |" for k, v in design["strata"].items()
    )
    (out / "README.md").write_text(
        README.format(
            osm_time=meta["timestamp_osm_base"],
            endpoint=meta["endpoint"],
            n_units=sum(v["n"] for v in design["strata"].values()),
            seed=design["seed"],
            x=design["access_x_m"],
            stop=F.PLANNED_STOP,
            share=design["share_forest_start_cells_within_x"],
            rows=rows,
            dem=f"{DEM_NOTICE} {DEM_LIABILITY}",
            env=env,
        ),
        encoding="utf-8",
    )
    osm = {k: meta[k] for k in ("endpoint", "timestamp_osm_base", "sha256", "n_ways", "bytes")}
    osm |= {k: meta.get(k) for k in ("retrieved_utc", "http_status")}
    public = {k: v for k, v in design.items() if k != "units"}
    summary = {"schema": SCHEMA, "design": public, "osm": osm, **results}
    _write_json(out / "run_summary.json", summary)
    return summary


def run(
    root: Path,
    stages: Sequence[str] = STAGES,
    force: bool = False,
    refresh_osm: bool = False,
    resample: bool = False,
    visits_finished: bool = False,
) -> dict[str, Any]:
    """Run the listed stages into root/outputs/M1.9; return {stage: result}."""
    out = root / "outputs" / "M1.9"
    out.mkdir(parents=True, exist_ok=True)
    res: dict[str, Any] = {}
    query = F.overpass_query(query_bbox(load_aoi()))
    if "osm" in stages:
        if refresh_osm or not (out / "osm" / "overpass.json").exists():
            res["osm"] = stage(
                out,
                "osm",
                {"query": query},
                lambda: osm_stage(out, query, refresh_osm),
                OSM_FILES,
                True,
            )
        elif osm_cached(out, query):
            log.info("stage osm: cached snapshot kept (--refresh-osm downloads a new one)")
            res["osm"] = json.loads((out / "osm" / "meta.json").read_text())
        else:
            raise RuntimeError(
                "osm/overpass.json does not match meta.json (sha256 or query). It is not "
                "overwritten; restore it, or download a new snapshot with --refresh-osm."
            )
    if (out / "osm" / "meta.json").exists():
        backfill_meta(out)
    if "design" in stages:
        params = {
            "schema": SCHEMA,
            "seed": F.SEED,
            "sizes": F.SAMPLE_SIZES,
            "osm": _sha(out / "osm" / "overpass.json"),
            "inputs": design_inputs(root),
        }
        res["design"] = stage(
            out,
            "design",
            params,
            lambda: design_stage(out, root, resample),
            ("design/targets.geojson", "design/units.geojson", "design/design.json"),
            force or resample,
        )
    if "bundle" in stages:
        params = {
            "schema": SCHEMA,
            "design": _sha(out / "design" / "design.json"),
            "targets": _sha(out / "design" / "targets.geojson"),
            "template": _sha(root / TEMPLATE) if (root / TEMPLATE).exists() else None,
        }
        res["bundle"] = stage(
            out,
            "bundle",
            params,
            lambda: bundle_stage(out, root),
            (f"qfield/{F.GPKG_NAME}", f"qfield/basemap_{BASEMAP_STEM}.tif"),
            force,
        )
    if "sheet" in stages:
        params = {
            "schema": SCHEMA,
            "targets": _sha(out / "design" / "targets.geojson"),
            "design": _sha(out / "design" / "design.json"),
        }
        res["sheet"] = stage(
            out, "sheet", params, lambda: sheet_stage(out, root), ("sheet/index.html",), force
        )
    if "readme" in stages:
        res["readme"] = readme_stage(out)
    if "compare" in stages:
        res["compare"] = compare_stage(out, root, visits_finished)
    return res


def main(argv: list[str] | None = None) -> int:
    """Run the M1.9 stages from the repository root; return the exit code."""
    ap = argparse.ArgumentParser(prog="python -m highland.field_run", description=__doc__)
    ap.add_argument("stages", nargs="*", help=f"{', '.join(STAGES)} (default) or compare")
    ap.add_argument("--root", default=".", help="repository root")
    ap.add_argument("--force", action="store_true", help="recompute (keeps the OSM snapshot)")
    ap.add_argument("--refresh-osm", action="store_true", help="download a new OSM snapshot")
    ap.add_argument("--resample", action="store_true", help="allow the committed sample to change")
    ap.add_argument(
        "--visits-finished",
        action="store_true",
        help="required by compare: all field visits are over (its report unblinds the reader)",
    )
    args = ap.parse_args(argv)
    stages = args.stages or list(STAGES)
    unknown = set(stages) - {*STAGES, "compare"}
    if unknown:
        ap.error(f"unknown stage(s): {', '.join(sorted(unknown))}")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    res = run(
        Path(args.root),
        stages,
        args.force,
        args.refresh_osm,
        args.resample,
        args.visits_finished,
    )
    return 0 if res.get("compare", {}).get("status", "ok") == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
