"""Web-Mercator tiling, Terrarium height encoding and PMTiles writers for the web viewer (M1.8).

Tiles are XYZ (y = 0 at the north), 256 px, EPSG:3857. Everything here is deterministic: the same
inputs give the same bytes with the same library builds.
"""

from __future__ import annotations

import io
import math
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pyogrio
from affine import Affine
from numpy.typing import NDArray
from PIL import Image
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import Writer
from rasterio.warp import Resampling, reproject, transform_bounds

TILE_SIZE = 256
EARTH_RADIUS_M = 6378137.0  # Web-Mercator sphere radius, m
ORIGIN_M = math.pi * EARTH_RADIUS_M  # half the width of the EPSG:3857 square, m
MAX_LAT_DEG = 85.05112878
TERRARIUM_OFFSET_M = 32768.0
Bounds = tuple[float, float, float, float]


def tile_bounds_3857(z: int, x: int, y: int) -> Bounds:
    """Return (west, south, east, north) of XYZ tile z/x/y in EPSG:3857 metres."""
    w = 2 * ORIGIN_M / 2**z
    return (-ORIGIN_M + x * w, ORIGIN_M - (y + 1) * w, -ORIGIN_M + (x + 1) * w, ORIGIN_M - y * w)


def _mercator(lon: float, lat: float) -> tuple[float, float]:
    lat = max(min(lat, MAX_LAT_DEG), -MAX_LAT_DEG)
    return (
        EARTH_RADIUS_M * math.radians(lon),
        EARTH_RADIUS_M * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)),
    )


def tile_range(bounds_lonlat: Bounds, z: int) -> list[tuple[int, int]]:
    """Return sorted (x, y) XYZ tiles at zoom z meeting (west, south, east, north) in degrees."""
    west, south, east, north = bounds_lonlat
    x0, y0 = _mercator(west, south)
    x1, y1 = _mercator(east, north)
    w, n = 2 * ORIGIN_M / 2**z, 2**z - 1

    def clamp(v: float) -> int:
        return min(max(math.floor(v / w), 0), n)

    xs = range(clamp(x0 + ORIGIN_M), clamp(x1 + ORIGIN_M) + 1)
    ys = range(clamp(ORIGIN_M - y1), clamp(ORIGIN_M - y0) + 1)
    return [(x, y) for x in xs for y in ys]


def native_maxzoom(res_m: float, lat_deg: float) -> int:
    """Return the smallest zoom whose 256 px tile pixel at latitude lat_deg is <= res_m metres."""
    pixel0 = 2 * ORIGIN_M / TILE_SIZE * math.cos(math.radians(lat_deg))
    return max(0, math.ceil(math.log2(pixel0 / res_m)))


def raster_bounds_lonlat(shape: tuple[int, int], transform: Affine, crs: str) -> Bounds:
    """Return (west, south, east, north) in degrees of a north-up (rows, cols) grid in `crs`."""
    ny, nx = shape
    left, top = transform.c, transform.f
    right, bottom = left + transform.a * nx, top + transform.e * ny
    return transform_bounds(crs, "EPSG:4326", left, bottom, right, top)


def render_tile(
    arr: NDArray,
    transform: Affine,
    crs: str,
    z: int,
    x: int,
    y: int,
    resampling: Resampling = Resampling.bilinear,
    nodata: float = np.nan,
) -> NDArray[np.float32]:
    """Warp a (rows, cols) or (bands, rows, cols) grid to tile z/x/y; float32, NaN outside data."""
    src = np.asarray(arr, np.float32)
    out = np.full((*src.shape[:-2], TILE_SIZE, TILE_SIZE), np.nan, np.float32)
    west, south, east, north = tile_bounds_3857(z, x, y)
    dst = Affine((east - west) / TILE_SIZE, 0, west, 0, -(north - south) / TILE_SIZE, north)
    reproject(
        src,
        out,
        src_transform=transform,
        src_crs=crs,
        dst_transform=dst,
        dst_crs="EPSG:3857",
        resampling=resampling,
        src_nodata=nodata,
        dst_nodata=np.nan,
    )
    return out


def encode_terrarium(elev_m: NDArray[np.floating]) -> NDArray[np.uint8]:
    """Return (rows, cols, 3) uint8 Terrarium RGB of heights in m (finite, -32768 to 32767)."""
    elev = np.asarray(elev_m, np.float64)
    if not np.isfinite(elev).all():
        raise ValueError("Terrarium has no no-data value: heights must all be finite.")
    v = np.round((elev + TERRARIUM_OFFSET_M) * 256).astype(np.int64)
    if v.min() < 0 or v.max() > 2**24 - 1:
        raise ValueError("height outside the Terrarium range")
    return np.stack([v >> 16, (v >> 8) & 255, v & 255], axis=-1).astype(np.uint8)


def decode_terrarium(rgb: NDArray[np.uint8]) -> NDArray[np.float64]:
    """Return heights in m from (rows, cols, 3) Terrarium RGB: R*256 + G + B/256 - 32768."""
    r, g, b = (np.asarray(rgb[..., i], np.float64) for i in range(3))
    return r * 256 + g + b / 256 - TERRARIUM_OFFSET_M


def encode_webp(pixels: NDArray[np.uint8]) -> bytes:
    """Return lossless WebP bytes of a (rows, cols, 3 or 4) uint8 image."""
    buf = io.BytesIO()
    Image.fromarray(pixels).save(buf, "WEBP", lossless=True, exact=True)
    return buf.getvalue()


def write_raster_pmtiles(
    tiles: Mapping[tuple[int, int, int], bytes],
    path: str | Path,
    tile_type: TileType,
    bounds: Bounds,
    metadata: Mapping[str, Any],
) -> Path:
    """Write {(z, x, y): encoded image} to a PMTiles archive; `bounds` in degrees."""
    if not tiles:
        raise ValueError("no tiles to write")
    dst = Path(path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    zooms = sorted({z for z, _, _ in tiles})
    west, south, east, north = (int(round(v * 1e7)) for v in bounds)
    header = {
        "tile_type": tile_type,
        "tile_compression": Compression.NONE,
        "min_lon_e7": west,
        "min_lat_e7": south,
        "max_lon_e7": east,
        "max_lat_e7": north,
        "center_zoom": zooms[0],
        "center_lon_e7": (west + east) // 2,
        "center_lat_e7": (south + north) // 2,
    }
    with dst.open("wb") as f:
        writer = Writer(f)
        for tid, data in sorted((zxy_to_tileid(*k), v) for k, v in tiles.items()):
            writer.write_tile(tid, data)
        writer.finalize(header, dict(metadata))
    return dst


def _ogr2ogr() -> str:
    local = Path(sys.prefix) / "bin" / "ogr2ogr"
    exe = str(local) if local.exists() else shutil.which("ogr2ogr")
    if exe is None:
        raise RuntimeError("ogr2ogr not found; it ships with the conda GDAL package")
    return exe


def write_vector_pmtiles(
    layers: Mapping[str, gpd.GeoDataFrame], path: str | Path, minzoom: int, maxzoom: int
) -> Path:
    """Write named layers (any CRS) to one vector PMTiles (MVT) without simplification."""
    dst = Path(path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        gpkg = Path(tmp) / "layers.gpkg"
        for i, (name, gdf) in enumerate(layers.items()):
            pyogrio.write_dataframe(
                gdf.to_crs("EPSG:4326"),
                gpkg,
                layer=name,
                driver="GPKG",
                append=i > 0,
                promote_to_multi=True,
                geometry_type="MultiPolygon",
            )
        cmd = [_ogr2ogr(), "-f", "PMTiles", str(dst), str(gpkg)]
        for opt in (f"MINZOOM={minzoom}", f"MAXZOOM={maxzoom}", "SIMPLIFICATION=0", "NAME=vectors"):
            cmd += ["-dsco", opt]
        res = subprocess.run(
            cmd, capture_output=True, text=True, env={**os.environ, "GDAL_NUM_THREADS": "1"}
        )
        if res.returncode != 0 or res.stderr.strip():
            raise RuntimeError(f"ogr2ogr failed ({res.returncode}): {res.stderr.strip()}")
    return dst
