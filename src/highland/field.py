"""M1.9 field check: OSM access, sample, QField bundle, sheet and field-vs-map comparison.

Metric work is in EPSG:32644 (metres); exports are EPSG:4326. Nothing here touches the network.
"""

from __future__ import annotations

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
