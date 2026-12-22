"""M1.9 field check: OSM access, sample, QField bundle, sheet and field-vs-map comparison.

Metric work is in EPSG:32644 (metres); exports are EPSG:4326. Nothing here touches the network.
"""

from __future__ import annotations

import base64
import html
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely
from affine import Affine
from numpy.typing import NDArray
from scipy import ndimage

from highland.aoi import AOI_CRS, WORK_CRS
from highland.io import (
    FIELD_CLASSES,
    OPENED_VALUES,
    OPENNESS_METHODS,
    REMOVAL_TYPES,
    REPLANTED_VALUES,
)
from highland.viewer import WEAK_PATCH_IDS

# Eligible road and path values (ADR 0035; https://wiki.openstreetmap.org/wiki/Key:highway).
ROAD_VALUES: tuple[str, ...] = (
    "motorway",
    "trunk",
    "primary",
    "secondary",
    "tertiary",
    "unclassified",
    "residential",
    "living_street",
    "service",
    "road",
    "motorway_link",
    "trunk_link",
    "primary_link",
    "secondary_link",
    "tertiary_link",
    "track",
)
PATH_VALUES: tuple[str, ...] = ("path", "footway", "bridleway", "steps", "cycleway")
ELIGIBLE_HIGHWAY: tuple[str, ...] = ROAD_VALUES + PATH_VALUES

# Design (ADR 0034). S1 is a census; the other sizes are the owner's approved defaults.
STRATA: tuple[str, ...] = ("S1", "S2", "S3a", "S3b")
STRATUM_LABELS: dict[str, str] = {
    "S1": "kept patch",
    "S2": "below-floor component",
    "S3a": "buffer control",
    "S3b": "interior control",
}
SAMPLE_SIZES: dict[str, int | None] = {"S1": None, "S2": 22, "S3a": 25, "S3b": 25}
SEED = 20261222
AOI_INSET_M = 15.0  # control centres lie at least half a cell inside the AOI (ADR 0034)
TEA_NOTE_IDS: tuple[str, ...] = ("2024-r243c313",)  # ADR 0029: one-year dip, may be tea pruning


# ---- access ----------------------------------------------------------------------------------


def overpass_query(bbox_lonlat: Sequence[float], date: str | None = None) -> str:
    """Return an Overpass QL query for highway ways in (w, s, e, n) degrees; `date` is ISO UTC.

    `out geom` only: no metadata is requested, so no user names are downloaded.
    """
    w, s, e, n = bbox_lonlat
    when = f'[date:"{date}"]' if date else ""
    return (
        f'[out:json][timeout:180]{when};way["highway"]({s:.6f},{w:.6f},{n:.6f},{e:.6f});out geom;'
    )


def parse_overpass(js: dict[str, Any]) -> gpd.GeoDataFrame:
    """Return ways as EPSG:4326 lines (deg) with highway, tracktype, access and osm_id columns."""
    remark = str(js.get("remark", ""))
    if "runtime error" in remark:
        raise ValueError(f"Overpass returned an error: {remark}")
    rows, geoms = [], []
    for el in js["elements"]:
        pts = [(g["lon"], g["lat"]) for g in el.get("geometry", []) if g]
        if el.get("type") != "way" or len(pts) < 2:
            continue
        tags = el.get("tags", {})
        rows.append(
            {
                "osm_id": int(el["id"]),
                "highway": tags.get("highway"),
                "tracktype": tags.get("tracktype"),
                "access": tags.get("access"),
            }
        )
        geoms.append(shapely.LineString(pts))
    cols = ["osm_id", "highway", "tracktype", "access"]
    return gpd.GeoDataFrame(pd.DataFrame(rows, columns=cols), geometry=geoms, crs=AOI_CRS)


def eligible_ways(roads: gpd.GeoDataFrame, values: Sequence[str] = ELIGIBLE_HIGHWAY):
    """Return the ways with an eligible `highway` value and not `access=no`, in EPSG:32644 (m)."""
    keep = roads.highway.isin(list(values)) & (roads.access != "no")
    return roads[keep].to_crs(WORK_CRS).reset_index(drop=True)


def road_distance(
    points: gpd.GeoSeries, roads: gpd.GeoDataFrame, values: Sequence[str] = ELIGIBLE_HIGHWAY
) -> pd.DataFrame:
    """Return, per point, straight-line distance (m) to the nearest eligible way and its tags.

    Columns road_dist_m (>= 0), road_highway, road_access, road_x, road_y (nearest point, UTM m).
    """
    ways = eligible_ways(roads, values)
    if ways.empty:
        raise ValueError("no eligible road or path in the OSM data")
    pts = np.asarray(points.to_crs(WORK_CRS).values)
    tree = shapely.STRtree(np.asarray(ways.geometry.values))
    (ip, iw), dist = tree.query_nearest(pts, all_matches=False, return_distance=True)
    order = np.argsort(ip)
    iw, dist = iw[order], dist[order]
    lines = np.asarray(ways.geometry.values)[iw]
    ends = shapely.shortest_line(pts, lines)
    near = np.array([line.coords[-1] for line in ends], float)
    return pd.DataFrame(
        {
            "road_dist_m": dist,
            "road_highway": ways.highway.to_numpy()[iw],
            "road_access": ways.access.to_numpy()[iw],
            "road_x": near[:, 0],
            "road_y": near[:, 1],
        },
        index=points.index,
    )


def _sample(dem: NDArray, transform: Affine, x: NDArray, y: NDArray) -> NDArray[np.float64]:
    """Return bilinear elevations (m) at UTM points; NaN outside the grid of cell centres."""
    col = (x - transform.c) / transform.a - 0.5
    row = (y - transform.f) / transform.e - 0.5
    ny, nx = dem.shape
    out = np.full(x.shape, np.nan)
    ok = (col >= 0) & (row >= 0) & (col <= nx - 1) & (row <= ny - 1)
    r, c = row[ok], col[ok]
    r0 = np.minimum(np.floor(r).astype(int), ny - 2)
    c0 = np.minimum(np.floor(c).astype(int), nx - 2)
    fr, fc = r - r0, c - c0
    top = dem[r0, c0] * (1 - fc) + dem[r0, c0 + 1] * fc
    bot = dem[r0 + 1, c0] * (1 - fc) + dem[r0 + 1, c0 + 1] * fc
    out[ok] = top * (1 - fr) + bot * fr
    return out


def access_profile(
    target: tuple[float, float],
    road_xy: tuple[float, float],
    dem: NDArray[np.floating],
    transform: Affine,
) -> dict[str, float]:
    """Return elev_diff_m (target minus road) and max_slope_deg (0-90) along the straight line.

    The DEM (m) is sampled every half cell; the slope is the gradient along the line, not the
    terrain slope across it. A line shorter than 1 m has slope 0.
    """
    (x0, y0), (x1, y1) = road_xy, target
    length = math.hypot(x1 - x0, y1 - y0)
    n = max(1, math.ceil(length / (abs(transform.a) / 2)))
    t = np.linspace(0, 1, n + 1)
    z = _sample(np.asarray(dem, float), transform, x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
    slope = 0.0
    if length >= 1.0:
        slope = float(np.degrees(np.arctan(np.nanmax(np.abs(np.diff(z))) / (length / n))))
    return {"elev_diff_m": float(z[-1] - z[0]), "max_slope_deg": slope}


# ---- design --------------------------------------------------------------------------------------


def control_id(row: int, col: int) -> str:
    """Return the id "ctl-r{row}c{col}" of a 30 m control cell (ADR 0017 grid indices)."""
    return f"ctl-r{row:03d}c{col:03d}"


def _cell_units(
    cells: NDArray[np.bool_], transform: Affine, roads: gpd.GeoDataFrame, x_max: float
) -> gpd.GeoDataFrame:
    rows, cols = np.nonzero(cells)
    x = transform.c + (cols + 0.5) * transform.a
    y = transform.f + (rows + 0.5) * transform.e
    dist = road_distance(gpd.GeoSeries(shapely.points(x, y), crs=WORK_CRS), roads)
    keep = dist.road_dist_m.to_numpy() <= x_max
    rows, cols, x, y = rows[keep], cols[keep], x[keep], y[keep]
    half_x, half_y = abs(transform.a) / 2, abs(transform.e) / 2
    out = pd.DataFrame(
        {
            "unit_id": [control_id(r, c) for r, c in zip(rows, cols, strict=True)],
            "year": pd.array([pd.NA] * len(rows), dtype="Int16"),
            "n_cells": 1,
            "x": x,
            "y": y,
        }
    )
    out = out.join(dist[keep].reset_index(drop=True))
    return gpd.GeoDataFrame(
        out, geometry=shapely.box(x - half_x, y - half_y, x + half_x, y + half_y), crs=WORK_CRS
    )


def populations(
    patches: gpd.GeoDataFrame,
    detected: NDArray[np.bool_],
    mask: NDArray[np.bool_],
    transform: Affine,
    aoi_utm: shapely.Geometry,
    roads: gpd.GeoDataFrame,
) -> tuple[dict[str, gpd.GeoDataFrame], float]:
    """Return the four strata and the access cut-off X (m, the farthest kept target from a way).

    `patches` holds every component in EPSG:32644 with unit_id, year, n_cells, kept, x, y (target,
    m). `detected` and `mask` (forest at start) are (y, x) on the 30 m grid. S3a are non-detected
    mask cells 8-adjacent to a detection, S3b the other non-detected mask cells; S2, S3a and S3b
    are restricted to targets within X of a way.
    """
    units = patches.reset_index(drop=True)
    target = gpd.GeoSeries(shapely.points(units.x, units.y), crs=WORK_CRS)
    units = units.join(road_distance(target, roads))
    kept = units.kept.astype(bool)
    x_max = float(units.road_dist_m[kept].max())
    ny, nx = mask.shape
    rows, cols = np.indices((ny, nx))
    pts = shapely.points(
        transform.c + (cols + 0.5) * transform.a, transform.f + (rows + 0.5) * transform.e
    )
    inside = shapely.contains(aoi_utm, pts) & (
        shapely.distance(aoi_utm.boundary, pts) >= AOI_INSET_M
    )
    ring = ndimage.binary_dilation(detected, structure=np.ones((3, 3), bool)) & ~detected
    pool = mask & ~detected & inside
    pops = {
        "S1": units[kept],
        "S2": units[~kept & (units.road_dist_m <= x_max)],
        "S3a": _cell_units(pool & ring, transform, roads, x_max),
        "S3b": _cell_units(pool & ~ring, transform, roads, x_max),
    }
    return pops, x_max


def draw(pop: pd.DataFrame, n: int | None, seed: int | Sequence[int]) -> pd.DataFrame:
    """Return a simple random sample of n units (None = census) with N, n, pi and visit_order.

    Units are sorted by unit_id first, so the result depends only on the ids and the seed. The
    visit order (1..n) is a random permutation: any completed prefix is itself a random sample.
    """
    big_n = len(pop)
    size = big_n if n is None else n
    if size > big_n:
        raise ValueError(f"the frame holds {big_n} units, fewer than the planned {size}")
    ordered = pop.sort_values("unit_id").reset_index(drop=True)
    pick = np.random.default_rng(seed).permutation(big_n)[:size]
    out = ordered.iloc[pick].copy()
    out["frame_n"] = big_n
    out["sample_n"] = size
    out["pi"] = size / big_n if big_n else math.nan
    out["visit_order"] = np.arange(1, size + 1)
    return out.reset_index(drop=True)


def draw_all(
    pops: dict[str, gpd.GeoDataFrame],
    sizes: dict[str, int | None] = SAMPLE_SIZES,
    seed: int = SEED,
) -> gpd.GeoDataFrame:
    """Draw every stratum with its own stream of `seed`; return the sampled units (EPSG:32644)."""
    parts = []
    for k, name in enumerate(STRATA, start=1):
        part = draw(pops[name], sizes[name], [seed, k])
        part["stratum"] = name
        parts.append(part)
    out = pd.concat(parts, ignore_index=True)
    ids = out.unit_id
    if ids.duplicated().any():
        raise RuntimeError("a unit was drawn twice: the strata are not disjoint")
    out["weak"] = ids.isin(WEAK_PATCH_IDS)
    return gpd.GeoDataFrame(out, geometry="geometry", crs=WORK_CRS)


def target_points(units: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Return one EPSG:4326 point per sampled unit (the spot to walk to).

    Columns: target_id, stratum, x, y (UTM m), lon, lat (deg), edge_margin_m (>= 0, distance to the
    unit boundary), weak, year (label season-year, NA for controls), area_ha, visit_order and the
    sampling fields.
    """
    pts = shapely.points(units.x.to_numpy(), units.y.to_numpy())
    margin = shapely.distance(pts, shapely.boundary(np.asarray(units.geometry.values)))
    geo = gpd.GeoSeries(pts, crs=WORK_CRS).to_crs(AOI_CRS)
    out = pd.DataFrame(
        {
            "target_id": units.unit_id.to_numpy(),
            "stratum": units.stratum.to_numpy(),
            "visit_order": units.visit_order.to_numpy(),
            "year": units.year.astype("Int16").array,
            "n_cells": units.n_cells.astype(int).to_numpy(),
            "area_ha": np.round(units.n_cells.to_numpy() * 0.09, 2),
            "weak": units.weak.to_numpy(),
            "x": np.round(units.x.to_numpy(), 1),
            "y": np.round(units.y.to_numpy(), 1),
            "lon": np.round(geo.x.to_numpy(), 6),
            "lat": np.round(geo.y.to_numpy(), 6),
            "edge_margin_m": np.round(margin, 1),
            "road_dist_m": np.round(units.road_dist_m.to_numpy(), 1),
            "road_highway": units.road_highway.to_numpy(),
            "frame_n": units.frame_n.to_numpy(),
            "sample_n": units.sample_n.to_numpy(),
            "pi": units.pi.to_numpy(),
        }
    )
    return gpd.GeoDataFrame(out, geometry=geo.to_numpy(), crs=AOI_CRS)


# ---- QField bundle -------------------------------------------------------------------------------

GPKG_NAME = "highland_field.gpkg"
VISIT_STATUSES: tuple[str, ...] = ("visited", "no_access", "unsafe", "not_attempted")
OBSERVATION_LAYERS: tuple[str, ...] = ("observations", "observations_private")
# name -> pandas dtype of the observation layers: ADR 0008 D3-D6 plus D7 of the M1.9 plan
OBSERVATION_SCHEMA: dict[str, str] = {
    "point_id": "object",
    "observed_at": "object",
    "observer": "object",
    "class": "object",
    "secondary_class": "object",
    "opened": "object",
    "opened_years_ago": "Int32",
    "patch_id": "object",
    "target_id": "object",
    "removal_type": "object",
    "replanted": "object",
    "canopy_open_pct": "Int32",
    "openness_method": "object",
    "photo_1": "object",
    "photo_2": "object",
    "photo_3": "object",
    "gps_accuracy_m": "float64",
    "gps_time_utc": "object",
    "position_source": "object",
    "position_averaged_count": "Int32",
    "notes": "object",
}
VALUE_MAPS: dict[str, tuple[str, ...]] = {
    "class": FIELD_CLASSES,
    "secondary_class": tuple(c for c in FIELD_CLASSES if c != "unsure"),
    "opened": OPENED_VALUES,
    "openness_method": OPENNESS_METHODS,
    "removal_type": REMOVAL_TYPES,
    "replanted": REPLANTED_VALUES,
}
# QGIS expressions of docs/field/form.md, applied when a point is created (never on update)
DEFAULTS: dict[str, str] = {
    "point_id": "uuid('WithoutBraces')",
    "observed_at": ("replace(format_date(now(), 'yyyy-MM-dd HH:mm:ss'), ' ', 'T') || '+05:30'"),
    "observer": "@cloud_username",
    "openness_method": "'visual'",
    "gps_accuracy_m": "@position_horizontal_accuracy",
    "gps_time_utc": "@position_timestamp",
    "position_source": "@position_source_name",
    "position_averaged_count": "@position_averaged_count",
}
RANGES: dict[str, tuple[int, int]] = {
    "opened_years_ago": (0, 200),
    "canopy_open_pct": (0, 100),
}
TARGET_EDITABLE: tuple[str, ...] = ("visit_status", "visit_note")


def empty_observations() -> gpd.GeoDataFrame:
    """Return an empty EPSG:4326 point layer with the observation fields."""
    data = {k: pd.Series([], dtype=t) for k, t in OBSERVATION_SCHEMA.items()}
    return gpd.GeoDataFrame(data, geometry=gpd.GeoSeries([], crs=AOI_CRS), crs=AOI_CRS)


def _option(parent: ET.Element, name: str, value: str, kind: str = "QString") -> None:
    ET.SubElement(parent, "Option", name=name, type=kind, value=value)


def qml_form(
    fields: Sequence[str],
    value_maps: Mapping[str, Sequence[str]],
    defaults: Mapping[str, str] | None = None,
    editable: Sequence[str] | None = None,
) -> str:
    """Return a QGIS QML (forms and fields only) for one layer; `editable` None = all fields."""
    root = ET.Element("qgis", version="3.34", styleCategories="Fields|Forms")
    conf = ET.SubElement(root, "fieldConfiguration")
    for name in fields:
        field_el = ET.SubElement(conf, "field", name=name)
        if name in value_maps:
            kind = "ValueMap"
        elif name in RANGES:
            kind = "Range"
        elif name.startswith("photo_"):
            kind = "ExternalResource"
        else:
            kind = "TextEdit"
        widget = ET.SubElement(field_el, "editWidget", type=kind)
        opts = ET.SubElement(ET.SubElement(widget, "config"), "Option", type="Map")
        if kind == "ValueMap":
            codes = ET.SubElement(opts, "Option", name="map", type="List")
            for code in value_maps[name]:
                _option(ET.SubElement(codes, "Option", type="Map"), code, code)
        elif kind == "Range":
            _option(opts, "Min", str(RANGES[name][0]), "int")
            _option(opts, "Max", str(RANGES[name][1]), "int")
            _option(opts, "Step", "1", "int")
        elif kind == "ExternalResource":
            _option(opts, "DocumentViewer", "1", "int")
            _option(opts, "RelativeStorage", "1", "int")
            _option(opts, "FileWidget", "true", "bool")
            _option(opts, "StorageMode", "0", "int")
        elif name == "notes":
            _option(opts, "IsMultiline", "true", "bool")
    if defaults:
        el = ET.SubElement(root, "defaults")
        for name in fields:
            if name in defaults:
                ET.SubElement(
                    el, "default", field=name, expression=defaults[name], applyOnUpdate="0"
                )
    if editable is not None:
        el = ET.SubElement(root, "editable")
        for name in fields:
            ET.SubElement(el, "field", name=name, editable="1" if name in editable else "0")
    return ET.tostring(root, encoding="unicode")


def layer_styles(target_fields: Sequence[str]) -> pd.DataFrame:
    """Return the GeoPackage `layer_styles` rows holding the default forms (QGIS convention)."""
    forms = {
        name: qml_form(list(OBSERVATION_SCHEMA), VALUE_MAPS, DEFAULTS)
        for name in OBSERVATION_LAYERS
    }
    forms["targets"] = qml_form(
        target_fields, {"visit_status": VISIT_STATUSES}, editable=TARGET_EDITABLE
    )
    rows = [
        {
            "f_table_catalog": "",
            "f_table_schema": "",
            "f_table_name": name,
            "f_geometry_column": "geom",
            "styleName": "highland_form",
            "styleQML": qml,
            "styleSLD": "",
            "useAsDefault": True,
            "description": "M1.9 field form (docs/field/form.md)",
            "owner": "",
            "ui": "",
        }
        for name, qml in forms.items()
    ]
    return pd.DataFrame(rows)


def write_qfield_bundle(dest: Path, layers: Mapping[str, gpd.GeoDataFrame]) -> Path:
    """Write one GeoPackage (EPSG:4326, deg): `layers`, two empty observation layers, forms.

    `layers` must include "targets" with visit_status and visit_note columns. The file is rebuilt
    from scratch, so do not point `dest` at a copy holding collected points.
    """
    dest = Path(dest)
    path = dest / GPKG_NAME
    if path.exists():
        for name in OBSERVATION_LAYERS:
            if pyogrio.read_info(path, layer=name)["features"] > 0:
                raise RuntimeError(f"{path} holds collected points; move it away first")
    dest.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    everything = dict(layers) | {name: empty_observations() for name in OBSERVATION_LAYERS}
    for name, gdf in everything.items():
        kwargs = {"geometry_type": "Point"} if name in OBSERVATION_LAYERS else {}
        if name in ("patches", "below_floor_sampled"):
            kwargs = {"geometry_type": "Unknown"}  # Polygon and MultiPolygon together
        pyogrio.write_dataframe(gdf.to_crs(AOI_CRS), path, layer=name, driver="GPKG", **kwargs)
    pyogrio.write_dataframe(
        layer_styles([c for c in layers["targets"].columns if c != "geometry"]),
        path,
        layer="layer_styles",
        driver="GPKG",
    )
    return path


def basemap_rgb(
    rgb: NDArray[np.floating], lo: float, hi: float, shade: NDArray[np.floating]
) -> NDArray[np.uint8]:
    """Return (3, y, x) uint8 from (3, y, x) reflectance stretched lo..hi, shaded by hillshade.

    `shade` is (y, x) 0-255 (NaN = none, left unshaded). Brightness is multiplied by
    0.6 + 0.4 x shade / 255 (display only); 0 marks pixels with no clear observation.
    """
    ok = np.isfinite(rgb).all(axis=0)
    scaled = np.clip((np.nan_to_num(rgb, nan=lo) - lo) / max(hi - lo, 1e-9), 0, 1)
    factor = np.where(np.isfinite(shade), 0.6 + 0.4 * np.nan_to_num(shade) / 255.0, 1.0)
    img = np.clip(np.rint(scaled * factor * 255), 1, 255).astype(np.uint8)
    return img * ok


# ---- printable sheet -----------------------------------------------------------------------------

OSM_CREDIT = "Map data from OpenStreetMap, https://www.openstreetmap.org/copyright"
MAP_HALF_M = 200.0  # smallest half-width of a sheet map
CORE_MARGIN_M = 45.0  # a patch with a core cell has its target this far inside; without, 15-21 m
SAFETY: tuple[str, ...] = (
    "Ask the owner or estate manager before entering land. Never enter without permission.",
    "Do not photograph homes or people, and do not record names.",
    "Tell someone your route and when you expect to be back. Do not take a slope you cannot "
    "climb down again; mark the unit as unsafe instead.",
    "Land that is private: record the point in the observations_private layer.",
)
CHECKLIST: tuple[str, ...] = (
    "stumps",
    "slash",
    "burn marks",
    "replanting",
    "current cover",
    "photos",
)


def unit_notes(patches: pd.DataFrame, ids: Sequence[str], margins: Sequence[float]) -> list[str]:
    """Return one note per unit id from the M1.7 attribute table (weak, tea, grass, margin)."""
    table = patches.set_index("patch_id")
    out = []
    for uid, margin in zip(ids, margins, strict=True):
        notes = []
        if uid in WEAK_PATCH_IDS:
            notes.append("weak detection (ADR 0029)")
        if uid in TEA_NOTE_IDS:
            notes.append(
                "NBR fell for one year only and it may be tea pruning: look for pruned tea"
            )
        if uid in table.index and table.loc[uid, "sh_grass_wc"] > 0.5:
            notes.append("WorldCover maps it as grass: look for stumps or slash")
        if not uid.startswith("ctl-") and margin < CORE_MARGIN_M:
            notes.append(
                f"target only {margin:.0f} m from the edge: check in QField that you are inside"
            )
        out.append("; ".join(notes))
    return out


def area_labels(x: NDArray, y: NDArray, bounds: Sequence[float]) -> list[str]:
    """Return a 3 x 3 compass cell (NW ... SE, C) of each UTM point within (w, s, e, n) metres."""
    w, s, e, n = bounds
    col = np.clip(((np.asarray(x) - w) / (e - w) * 3).astype(int), 0, 2)
    row = np.clip(((n - np.asarray(y)) / (n - s) * 3).astype(int), 0, 2)
    names = (("NW", "N", "NE"), ("W", "C", "E"), ("SW", "S", "SE"))
    return [names[r][c] for r, c in zip(row, col, strict=True)]


def _map_png(
    path: Path,
    target: tuple[float, float],
    unit: shapely.Geometry,
    roads: gpd.GeoDataFrame,
    basemap: NDArray[np.uint8],
    transform: Affine,
) -> None:
    """Write one north-up map (EPSG:32644) of a unit with the target, ways and a 100 m bar."""
    import matplotlib

    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt

    x, y = target
    w, s, e, n = unit.bounds
    # centred on the target, wide enough for the whole unit
    half = max(MAP_HALF_M, x - w + 40, e - x + 40, y - s + 40, n - y + 40)
    _, ny, nx = basemap.shape
    extent = (transform.c, transform.c + nx * transform.a, transform.f + ny * transform.e,
              transform.f)  # fmt: skip
    fig = plt.figure(figsize=(3.0, 3.0), dpi=100)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.imshow(basemap.transpose(1, 2, 0), extent=extent, interpolation="nearest")
    near = roads[roads.intersects(shapely.box(x - half, y - half, x + half, y + half))]
    for r in near.itertuples():
        path_like = r.highway in PATH_VALUES or r.highway == "track"
        xs, ys = r.geometry.xy
        ax.plot(xs, ys, color="white", lw=1.2 if path_like else 2.4, ls="--" if path_like else "-")
    gpd.GeoSeries([unit]).boundary.plot(ax=ax, color="#F0E442", linewidth=1.8)
    ax.plot(x, y, marker="+", ms=14, mew=2.2, color="#D55E00")
    bx, by = x - half * 0.9, y - half * 0.88
    ax.plot([bx, bx + 100], [by, by], color="black", lw=4)
    ax.plot([bx, bx + 100], [by, by], color="white", lw=2)
    ax.text(bx + 50, by + half * 0.05, "100 m", color="white", ha="center", fontsize=8)
    ax.text(x + half * 0.86, y + half * 0.84, "N", color="white", ha="center", fontsize=10)
    ax.set_xlim(x - half, x + half)
    ax.set_ylim(y - half, y + half)
    ax.set_aspect("equal")
    ax.axis("off")
    fig.savefig(path, dpi=100)
    plt.close(fig)


def _when(year: Any) -> str:
    return "no detection" if pd.isna(year) else f"event in {int(year) - 1} or {int(year)}"


def _card(r: Any, note: str, area: str, png: bytes) -> str:
    esc = html.escape
    what = f"{STRATUM_LABELS[r.stratum]} ({r.stratum})"
    boxes = " ".join(f"&#9744; {c}" for c in CHECKLIST)
    way = f"{r.road_dist_m:.0f} m to nearest {esc(str(r.road_highway))} (straight line)"
    rows = (
        ("Visit order", f"{r.visit_order} of {r.sample_n} in {r.stratum}"),
        ("Map says", f"{_when(r.year)}; {r.area_ha:.2f} ha"),
        ("Lat, lon", f"{r.lat:.6f}, {r.lon:.6f}"),
        ("UTM 44N", f"{r.x:.0f} E, {r.y:.0f} N"),
        ("Margin", f"{r.edge_margin_m:.0f} m from target to unit edge"),
        ("Access", way),
        (
            "Line to it",
            f"target {abs(r.elev_diff_m):.0f} m {'above' if r.elev_diff_m >= 0 else 'below'} "
            f"the way; steepest {r.max_slope_deg:.0f}&deg; (surface model, indicative)",
        ),
    )
    body = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in rows)
    note_html = f'<p class="note">Note: {esc(note)}</p>' if note else ""
    data = base64.b64encode(png).decode("ascii")
    return (
        f'<section class="card"><h2>{esc(r.target_id)} <small>{what}, area {area}</small></h2>'
        f'<div class="row"><img src="data:image/png;base64,{data}" alt="map of {esc(r.target_id)}">'
        f"<div><table>{body}</table>{note_html}<p>{boxes}</p>"
        '<p class="write">opened: yes / no / unsure&emsp;removal type: ________<br>'
        "class: ________&emsp;visit_status: ________</p></div></div></section>"
    )


_CSS = """
@page { size: A4; margin: 10mm; }
body { font-family: sans-serif; font-size: 10pt; max-width: 190mm; margin: auto; color: #000; }
h1 { font-size: 15pt; } h2 { font-size: 11pt; margin: 0 0 4px; }
.card { border: 1px solid #000; padding: 6px; margin: 0 0 6px; height: 128mm; overflow: hidden;
        break-inside: avoid; }
.row { display: flex; gap: 8px; } .row img { width: 75mm; height: 75mm; }
table { border-collapse: collapse; } th, td { text-align: left; padding: 1px 6px 1px 0;
        vertical-align: top; } .index td, .index th { border: 1px solid #999; padding: 1px 4px; }
.note { font-weight: bold; } .write { line-height: 2.2; }
.safety { border: 2px solid #000; padding: 4px 10px; }
.front { break-after: page; }
"""


def render_sheet(
    targets: gpd.GeoDataFrame,
    units: gpd.GeoDataFrame,
    roads: gpd.GeoDataFrame,
    patches: pd.DataFrame,
    basemap: tuple[NDArray[np.uint8], Affine],
    aoi_bounds_utm: Sequence[float],
    dest: Path,
    intro: str = "",
) -> Path:
    """Write sheet/index.html (self-contained; print to PDF) and maps/*.png; return the html path.

    `targets` has the design columns plus elev_diff_m and max_slope_deg; `units` holds the sampled
    polygons; `patches` is the M1.7 patches.csv; `basemap` is (3, y, x) uint8 and its transform.
    """
    dest = Path(dest)
    (dest / "maps").mkdir(parents=True, exist_ok=True)
    polys = dict(zip(units.unit_id, units.to_crs(WORK_CRS).geometry, strict=True))
    ways = eligible_ways(roads)
    t = pd.DataFrame(targets.drop(columns="geometry")).copy()
    t["area"] = area_labels(t.x.to_numpy(), t.y.to_numpy(), aoi_bounds_utm)
    t["note"] = unit_notes(patches, t.target_id, t.edge_margin_m)
    t = t.sort_values(["area", "stratum", "visit_order"]).reset_index(drop=True)
    cards = []
    for r in t.itertuples():
        png = dest / "maps" / f"{r.target_id}.png"
        _map_png(png, (r.x, r.y), polys[r.target_id], ways, *basemap)
        cards.append(_card(r, r.note, r.area, png.read_bytes()))
    index = "".join(
        f"<tr><td>{r.stratum}</td><td>{r.visit_order}</td><td>{html.escape(r.target_id)}</td>"
        f"<td>{r.area}</td><td>{r.road_dist_m:.0f}</td><td>&#9744;</td></tr>"
        for r in t.sort_values(["stratum", "visit_order"]).itertuples()
    )
    safety = "".join(f"<li>{s}</li>" for s in SAFETY)
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>M1.9 field-check sheet</title>
<style>{_CSS}</style></head><body>
<div class="front"><h1>Field-check sheet (M1.9)</h1>
<p>{html.escape(intro)}</p>
<div class="safety"><h2>Safety and permission</h2><ul>{safety}</ul></div>
<p><b>Order.</b> Within each stratum (S1, S2, S3a, S3b) take the units in visit order, so that the
ones you finish are still a random sample if you stop early. Cards are grouped by area
(NW ... SE) to help plan a day; never drop a unit because it is awkward: record why in
visit_status (visited, no_access, unsafe, not_attempted).</p>
<p><b>At each unit.</b> Stand inside it, at least your GPS accuracy from its edge; judge the 30 m
around you; record opened (stumps, slash, gap) of any age, removal type, replanting and the
current cover. In the maps: yellow = unit, orange cross = target, white = road, dashed = track or
path.</p>
<p>2D map of the layers on a computer: <code>python -m highland.viewer serve</code>.
3D views are for viewing, never for measuring.</p>
<p>{OSM_CREDIT}. Contains modified Copernicus Sentinel data 2026. Terrain: produced using
Copernicus WorldDEM-30 &copy; DLR e.V. 2010-2014 and &copy; Airbus Defence and Space GmbH
2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.</p>
</div>
<div class="front"><h2>Checklist of units ({len(t)})</h2>
<table class="index"><tr><th>stratum</th><th>order</th><th>id</th><th>area</th>
<th>m to way</th><th>done</th></tr>{index}</table></div>
{"".join(cards)}
<p>{OSM_CREDIT}.</p></body></html>
"""
    out = dest / "index.html"
    out.write_text(page, encoding="utf-8")
    return out


# ---- field against map ---------------------------------------------------------------------------

# Decisions of ADR 0036 (GPS, clock) and ADR 0038 (verdicts).
SEVERE_TYPES: tuple[str, ...] = ("clearfell", "burnt", "landslide")
CANOPY_DRMS_M: tuple[float, float] = (6.99, 9.13)  # Purfürst 2022: multi-, single-frequency
CLOCK_TOL_MIN = 30.0
GEOM_TOL_M = 1e-3  # reprojection round-off
VERDICTS: tuple[str, ...] = (
    "confirmed",
    "partial",
    "opened_other",
    "not_opened",
    "unsure",
    "outside_period",
    "not_visited",
)
EVALUABLE: tuple[str, ...] = ("confirmed", "partial", "not_opened")
NOT_VISITED_REASONS: tuple[str, ...] = (
    "no_access",
    "unsafe",
    "not_attempted",
    "no_usable_point",
)
ROWS: tuple[str, ...] = (
    "kept_non_weak",
    "kept_weak",
    "below_floor",
    "buffer_control",
    "interior_control",
)
Z95 = 1.959964


def _is_manual(points: pd.DataFrame) -> pd.Series:
    source = points.position_source.fillna("").astype(str).str.strip().str.lower()
    return points.gps_accuracy_m.isna() | (source == "manual")


def match_points(
    points: gpd.GeoDataFrame,
    targets: pd.DataFrame,
    units: gpd.GeoDataFrame,
    known_ids: Sequence[str] = (),
    drms_m: float | None = None,
) -> pd.DataFrame:
    """Return one row per field point: the sample unit holding it and whether it counts (m).

    `points` come from the field loader; `units` holds polygons with unit_id. status is "usable"
    (inside, at least the accuracy from the edge), "margin" (inside, too close to the edge),
    "manual" (inside, hand-placed or no accuracy) or "outside". `drms_m` raises smaller reported
    accuracies to this value (sensitivity). The declared target_id/patch_id is only checked.
    """
    known = set(known_ids) | set(targets.target_id)
    pts = points.to_crs(WORK_CRS)
    polys = units.to_crs(WORK_CRS)
    geoms = np.asarray(polys.geometry.values)
    xy = {r.target_id: (r.x, r.y) for r in targets.itertuples()}
    tree = shapely.STRtree(geoms)
    manual = _is_manual(points).to_numpy()
    rows = []
    for i, r in enumerate(pts.itertuples()):
        declared = next((v for v in (r.target_id, r.patch_id) if isinstance(v, str) and v), None)
        hit = [int(k) for k in tree.query(r.geometry, predicate="intersects")]
        unit, edge, dist = None, math.nan, math.nan
        status = "outside"
        acc = float(r.gps_accuracy_m) if pd.notna(r.gps_accuracy_m) else math.nan
        if drms_m is not None and not manual[i]:
            acc = max(acc, drms_m)
        if hit:
            k = max(hit, key=lambda k: geoms[k].boundary.distance(r.geometry))
            unit = str(polys.unit_id.iloc[k])
            edge = float(geoms[k].boundary.distance(r.geometry))
            tx, ty = xy[unit]
            dist = math.hypot(r.geometry.x - tx, r.geometry.y - ty)
            if manual[i]:
                status = "manual"
            else:
                status = "usable" if edge >= acc - GEOM_TOL_M else "margin"
        rows.append(
            {
                "point_id": r.point_id,
                "private": bool(r.private),
                "declared_id": declared,
                "declared_known": declared is None or declared in known,
                "unit_id": unit,
                "edge_dist_m": edge,
                "target_dist_m": dist,
                "accuracy_m": acc,
                "status": status,
                "id_mismatch": declared is not None and declared in known and declared != unit,
            }
        )
    cols = [
        "point_id",
        "private",
        "declared_id",
        "declared_known",
        "unit_id",
        "edge_dist_m",
        "target_dist_m",
        "accuracy_m",
        "status",
        "id_mismatch",
    ]
    return pd.DataFrame(rows, columns=cols)


def _verdict(p: Any, first_drop_year: int) -> tuple[str, float]:
    """Return (verdict, field opening year or NaN) of one field point row."""
    if p.opened == "unsure":
        return "unsure", math.nan
    if p.opened == "no":
        return "not_opened", math.nan
    year = math.nan
    if pd.notna(p.opened_years_ago):
        year = float(p.observed_at.tz_convert("Asia/Colombo").year - int(p.opened_years_ago))
        if year < first_drop_year:
            return "outside_period", year
    if p.removal_type in SEVERE_TYPES:
        return "confirmed", year
    return ("partial" if p.removal_type == "partial" else "opened_other"), year


def unit_verdicts(
    matches: pd.DataFrame,
    points: gpd.GeoDataFrame,
    targets: pd.DataFrame,
    first_drop_year: int,
    visits: pd.DataFrame | None = None,
    include_manual: bool = False,
) -> pd.DataFrame:
    """Return one row per sampled unit with its field verdict (the point nearest the target wins).

    `visits` holds target_id and visit_status from the QField targets layer. Units without a
    counting point are "not_visited" with the reason.
    """
    status = (
        dict(zip(visits.target_id, visits.visit_status, strict=True)) if visits is not None else {}
    )
    counting = {"usable", "manual"} if include_manual else {"usable"}
    by_id = points.set_index("point_id", drop=False)
    rows = []
    for t in targets.itertuples():
        here = matches[matches.unit_id == t.target_id]
        use = here[here.status.isin(counting)].sort_values(["target_dist_m", "point_id"])
        row = {
            "target_id": t.target_id,
            "stratum": t.stratum,
            "weak": bool(t.weak),
            "year": None if pd.isna(t.year) else int(t.year),
            "verdict": "not_visited",
            "reason": "",
            "point_id": None,
            "other_points": "",
            "field_year": math.nan,
            "class": None,
        }
        if use.empty:
            said = status.get(t.target_id)
            tried = not here.empty or (matches.declared_id == t.target_id).any()
            if said in ("no_access", "unsafe"):
                row["reason"] = said
            elif tried or said == "visited":
                row["reason"] = "no_usable_point"
            else:
                row["reason"] = "not_attempted"
        else:
            first = by_id.loc[use.point_id.iloc[0]]
            row["verdict"], row["field_year"] = _verdict(first, first_drop_year)
            row["point_id"] = use.point_id.iloc[0]
            row["other_points"] = ";".join(use.point_id.iloc[1:])
            row["class"] = str(first["class"])
        rows.append(row)
    return pd.DataFrame(rows)


def _row_name(stratum: str, weak: bool) -> str:
    if stratum == "S1":
        return "kept_weak" if weak else "kept_non_weak"
    return {"S2": "below_floor", "S3a": "buffer_control", "S3b": "interior_control"}[stratum]


def confusion_table(verdicts: pd.DataFrame) -> pd.DataFrame:
    """Return counts of units (map group by field verdict); not-visited split by reason."""
    cols = [v for v in VERDICTS if v != "not_visited"] + [
        f"not_visited_{r}" for r in NOT_VISITED_REASONS
    ]
    out = pd.DataFrame(0, index=pd.Index(ROWS, name="map"), columns=cols)
    for r in verdicts.itertuples():
        col = f"not_visited_{r.reason}" if r.verdict == "not_visited" else r.verdict
        out.loc[_row_name(r.stratum, r.weak), col] += 1
    out["total"] = out.sum(axis=1)
    return out


def two_by_two(verdicts: pd.DataFrame, detections: Sequence[str]) -> pd.DataFrame:
    """Return the 2 x 2 counts of the detection strata in `detections` against the controls.

    Field side: confirmed severe opening or not (partial and not opened). Other verdicts are left
    out; the confusion table counts them.
    """
    v = verdicts[verdicts.verdict.isin(EVALUABLE)]
    groups = (
        (f"mapped ({'+'.join(detections)})", v[v.stratum.isin(list(detections))]),
        ("no detection (S3a+S3b)", v[v.stratum.isin(["S3a", "S3b"])]),
    )
    return pd.DataFrame(
        [
            {
                "map": name,
                "field_confirmed": int((g.verdict == "confirmed").sum()),
                "field_not_confirmed": int((g.verdict != "confirmed").sum()),
                "of_which_partial": int((g.verdict == "partial").sum()),
            }
            for name, g in groups
        ]
    ).set_index("map")


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    """Return the Wilson score interval (0-1) for k successes in n trials; NaN if n = 0."""
    if n == 0:
        return math.nan, math.nan
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, mid - half), min(1.0, mid + half)


def stratum_estimates(verdicts: pd.DataFrame, frame_n: Mapping[str, int]) -> pd.DataFrame:
    """Return the share of confirmed severe openings (0-1, Wilson 95 % CI) per stratum.

    For S1, S2 this is the user's accuracy of the stratum; for S3a, S3b the omission rate. n_eval
    counts confirmed, partial and not opened; `nonresponse` counts not visited units.
    """
    groups = [(k, verdicts.stratum == k, frame_n[k]) for k in STRATA]
    s1 = verdicts.stratum == "S1"
    groups[1:1] = [
        ("S1 non-weak", s1 & ~verdicts.weak, int((s1 & ~verdicts.weak).sum())),
        ("S1 weak", s1 & verdicts.weak, int((s1 & verdicts.weak).sum())),
    ]
    rows = []
    for name, sel, big_n in groups:
        g = verdicts[sel]
        n_eval = int(g.verdict.isin(EVALUABLE).sum())
        k = int((g.verdict == "confirmed").sum())
        lo, hi = wilson(k, n_eval)
        rows.append(
            {
                "group": name,
                "N": big_n,
                "n_sampled": len(g),
                "n_eval": n_eval,
                "confirmed": k,
                "share": k / n_eval if n_eval else math.nan,
                "ci_lo": lo,
                "ci_hi": hi,
                "nonresponse": int((g.verdict == "not_visited").sum()),
            }
        )
    return pd.DataFrame(rows).set_index("group")


def zone_omission(estimates: pd.DataFrame) -> dict[str, float]:
    """Return the omission rate (0-1) of non-detected forest inside the access zone.

    S3a and S3b are weighted by their frame sizes. `se` is the stratified standard error (NaN if a
    stratum has fewer than 2 evaluable units; 0 when every unit agrees). bound_lo and bound_hi
    are the same weighting of the per-stratum Wilson limits: conservative, not an exact 95 % CI.
    """
    e = estimates.loc[["S3a", "S3b"]]
    w = e.N / e.N.sum()
    if (e.n_eval == 0).any():
        return {k: math.nan for k in ("share", "se", "bound_lo", "bound_hi")}
    se = math.nan
    if (e.n_eval >= 2).all():
        se = math.sqrt(float((w**2 * e.share * (1 - e.share) / (e.n_eval - 1)).sum()))
    return {
        "share": float((w * e.share).sum()),
        "se": se,
        "bound_lo": float((w * e.ci_lo).sum()),
        "bound_hi": float((w * e.ci_hi).sum()),
    }


def year_agreement(verdicts: pd.DataFrame) -> pd.DataFrame:
    """Return detection units with a field opening year: diff (field - label, years) and matches.

    strict: field year in [label - 1, label]; lenient: one more year either side (ADR 0038).
    """
    v = verdicts[
        verdicts.stratum.isin(["S1", "S2"])
        & verdicts.verdict.isin(["confirmed", "partial", "opened_other"])
        & verdicts.field_year.notna()
    ]
    diff = (v.field_year - v.year.astype(float)).astype(int)
    return pd.DataFrame(
        {
            "target_id": v.target_id,
            "label_year": v.year.astype(int),
            "field_year": v.field_year.astype(int),
            "diff": diff,
            "strict": diff.between(-1, 0),
            "lenient": diff.between(-2, 1),
        }
    )


def clock_check(points: pd.DataFrame, tol_min: float = CLOCK_TOL_MIN) -> pd.DataFrame:
    """Return the points whose GPS time and observed_at differ by `tol_min` minutes or more."""
    diff = (points.gps_time_utc - points.observed_at).dt.total_seconds() / 60
    bad = diff.abs() >= tol_min
    return pd.DataFrame({"point_id": points.point_id[bad], "diff_min": diff[bad].round(1)})


def _md(table: pd.DataFrame, index: bool = True) -> str:
    t = table.reset_index() if index else table
    fmt = [
        ["" if pd.isna(v) else f"{v:.2f}" if isinstance(v, float) else str(v) for v in row]
        for row in t.itertuples(index=False)
    ]
    head = "| " + " | ".join(map(str, t.columns)) + " |"
    rule = "|" + "---|" * len(t.columns)
    return "\n".join([head, rule, *("| " + " | ".join(r) + " |" for r in fmt)])


def _omission_line(zone: Mapping[str, float]) -> str:
    head = "Omission rate in non-detected forest inside the access zone"
    tail = "This is not an area-weighted accuracy of the whole AOI."
    if math.isnan(zone["share"]):
        return f"{head}: not estimable (S3a or S3b has no evaluable unit). {tail}"
    se = "not estimable" if math.isnan(zone["se"]) else f"{zone['se']:.3f}"
    return (
        f"{head}: {zone['share']:.3f} (stratified SE {se}; weighted Wilson limits "
        f"{zone['bound_lo']:.3f} to {zone['bound_hi']:.3f}). {tail}"
    )


def compare_report(
    points: gpd.GeoDataFrame,
    targets: pd.DataFrame,
    units: gpd.GeoDataFrame,
    known_ids: Sequence[str],
    frame_n: Mapping[str, int],
    first_drop_year: int,
    visits: pd.DataFrame | None = None,
) -> tuple[str, pd.DataFrame]:
    """Return (markdown report without any coordinates, confusion table) for the field points."""
    matches = match_points(points, targets, units, known_ids)
    verdicts = unit_verdicts(matches, points, targets, first_drop_year, visits)
    table = confusion_table(verdicts)
    est = stratum_estimates(verdicts, frame_n)
    zone = zone_omission(est)
    years = year_agreement(verdicts)
    clock = clock_check(points)
    out = [
        "# M1.9 field check: field against map",
        "",
        f"{len(points)} field points ({int(points.private.sum())} on private land), "
        f"{len(targets)} sampled units. Rules: ADR 0036 (GPS) and ADR 0038 (verdicts).",
        "Confirmed = severe opening (clearfell, burnt, landslide). Partial openings are not "
        "omissions: severity below a clear drop is not mapped (ADR 0025).",
        "",
        "## Units by map group and field verdict",
        "",
        _md(table),
        "",
        "## 2 x 2: kept patches against controls",
        "",
        _md(two_by_two(verdicts, ["S1"])),
        "",
        "## 2 x 2: any detection against controls",
        "",
        _md(two_by_two(verdicts, ["S1", "S2"])),
        "",
        "## Share confirmed per stratum (Wilson 95 % CI)",
        "",
        _md(est),
        "",
        "S1 is a census of the kept patches; its interval is for reference only. "
        "S1 and S2 targets are chosen spots inside patches.",
        "",
        _omission_line(zone),
    ]
    if (est.loc[list(STRATA), "nonresponse"] > 0).any():
        out += ["", "**Non-response is above zero:** the visited units are no longer a random "
                "sample; read the intervals with care."]  # fmt: skip
    out += ["", "## Opening year", ""]
    if years.empty:
        out.append("No detection unit has a field estimate of the opening year.")
    else:
        dist = years["diff"].value_counts().sort_index()
        out += [
            f"{len(years)} units: strict agreement {int(years.strict.sum())}, lenient "
            f"{int(years.lenient.sum())}. Field year minus label year: "
            + ", ".join(f"{k:+d}: {v}" for k, v in dist.items()),
        ]
    classed = verdicts[verdicts["class"].notna()]
    if len(classed):
        out += [
            "",
            "## Verdict by field class",
            "",
            _md(pd.crosstab(classed["class"], classed.verdict)),
        ]
    out += ["", "## GPS rule sensitivity (confirmed / evaluable units)", ""]
    variants = [("reported accuracy", None, False)]
    variants += [(f"at least {d} m", d, False) for d in CANOPY_DRMS_M]
    variants.append(("reported, hand-placed included", None, True))
    rows = []
    for name, drms, manual in variants:
        m = match_points(points, targets, units, known_ids, drms)
        v = unit_verdicts(m, points, targets, first_drop_year, visits, manual)
        e = stratum_estimates(v, frame_n).loc[list(STRATA)]
        cells = zip(e.index, e.confirmed, e.n_eval, strict=True)
        rows.append({"rule": name} | {k: f"{int(c)}/{int(n)}" for k, c, n in cells})
    out += [_md(pd.DataFrame(rows), index=False), "", "## Points to check", ""]
    listed = {
        "hand-placed or without accuracy (not counted)": matches.point_id[
            matches.status == "manual"
        ],
        "inside a unit but too close to its edge": matches.point_id[matches.status == "margin"],
        "unknown target_id or patch_id": matches.point_id[~matches.declared_known],
        "declared id differs from the unit the point is in": matches.point_id[matches.id_mismatch],
        "outside every sampled unit (reference points only)": matches.point_id[
            matches.status == "outside"
        ],
        f"clock differs from GPS time by {CLOCK_TOL_MIN:.0f} min or more": clock.point_id,
        "other points in a unit already decided": pd.Series(
            [p for v in verdicts.other_points if v for p in v.split(";")], dtype=object
        ),
    }
    out += [f"- {k}: {', '.join(map(str, v)) if len(v) else 'none'}" for k, v in listed.items()]
    return "\n".join(out) + "\n", table
