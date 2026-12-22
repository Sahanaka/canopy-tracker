"""M1.9 field check: OSM access, sample, QField bundle, sheet and field-vs-map comparison.

Metric work is in EPSG:32644 (metres); exports are EPSG:4326. Nothing here touches the network.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from affine import Affine
from numpy.typing import NDArray

from highland.aoi import AOI_CRS, WORK_CRS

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
