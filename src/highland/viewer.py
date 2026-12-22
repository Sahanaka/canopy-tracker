# ruff: noqa: E501
"""Build viewer/data/ from outputs/ for the static web viewer, and serve it locally.

`python -m highland.viewer build` (offline, deterministic), `... serve` (static server with HTTP
Range support, which PMTiles needs), `... vendor` (download the pinned CDN files for the offline
browser test). 3D is for viewing only: every number shown comes from the 2D outputs.
"""

from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import logging
import math
import os
import re
import urllib.request
from collections.abc import Sequence
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import shapely
from affine import Affine
from numpy.typing import NDArray
from pmtiles.tile import TileType
from rasterio.warp import transform_bounds

from highland import patches as P
from highland import tiles as T
from highland.composites import SEASONS
from highland.disturbance_run import YEARS

log = logging.getLogger(__name__)

SCHEMA = 1
MAPLIBRE_VERSION = "6.23.1"
PMTILES_VERSION = "4.5.0"
_ML = f"https://unpkg.com/maplibre-gl@{MAPLIBRE_VERSION}/dist"
# url -> sha256 of every third-party file the page requests (ADR 0033)
VENDOR: dict[str, str] = {
    f"{_ML}/maplibre-gl.mjs": "f99eb3be858d8282bb7d02c7b5523e733b5a1dbd2ed9fcd80ca0439d9ee2b2f5",
    f"{_ML}/maplibre-gl-worker.mjs": "e3fcb6ebf12f6192267019387b9d430c84303a78102e8270340f5366099dbd57",
    f"{_ML}/maplibre-gl.css": "f93fe18e5d97ae0253cd2466781e5fb0f44504f89506b8d7a6eb5913c10a5f08",
    f"https://unpkg.com/pmtiles@{PMTILES_VERSION}/dist/pmtiles.js": "caf981bc46f6327ee7e65d5dc964d89d38a69f60edca2bd4c5c890c21b554c6c",
}

MIN_ZOOM = 10
S2_RES_M = 10.0
DEM_RES_M = 30.0
DEM_ACQUIRED = "2011 to 2015"  # TanDEM-X acquisitions of GLO-30, source in ADR 0030
DEM_LAST_FULL_LABEL = 2015  # last label year that can fall in the 2011–2015 acquisitions
MIN_CELLS = 13  # ADR 0028; the ADR 0029 weak list is valid only for this floor
WEAK_PATCH_IDS = ("2019-r009c110", "2026-r256c262", "2005-r327c126")  # ADR 0029
STRETCH_PERCENTILES = (2.0, 98.0)  # display convention (ADR 0031)
STRETCH_MIN_OBS = 3  # ADR 0013 D3
HILLSHADE = {"method": "basic", "direction_deg": 315, "altitude_deg": 45, "anchor": "map"}
EXAGGERATION_OPTIONS = (1, 2, 3)  # default is the first (ADR 0032)
SIZE_LIMIT_MB = 100
BUILD_FILES = (
    "terrain.pmtiles",
    "s2_truecolour.pmtiles",
    "vectors.pmtiles",
    "patches_index.json",
    "manifest.json",
)
INDEX_FIELDS = (
    "patch_id",
    "year",
    "year_from",
    "year_to",
    "drop_mean",
    "area_ha",
    "at_aoi_edge",
    "at_mask_edge",
    "slope_mean",
    "shadow_share",
    "sh_above_lvl_1y",
    "sh_above_lvl_2y",
    "sh_season_unc",
    "sh_dip",
    "lon",
    "lat",
)

TITLE = "Highland Canopy: severe NBR drops (stand-replacing or burn-type), Bandarawela–Haputale"
FOOTER = (
    "3D is for viewing, not measuring. Every number comes from the 2D outputs (outputs/M1.7). "
    "Terrain: Copernicus GLO-30 DSM (canopy included)."
)
DEM_NOTICE = (
    "Terrain produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and "
    "Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved."
)
DEM_LIABILITY = (
    "The organisations in charge of the Copernicus programme by law or by delegation do not incur "
    "any liability for any use of the Copernicus WorldDEM-30."
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, obj: Any) -> None:
    path.write_text(
        json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def _read_band(path: Path, name: str) -> tuple[NDArray, Affine, str]:
    with rasterio.open(path) as src:
        i = list(src.descriptions).index(name) + 1
        return src.read(i), src.transform, str(src.crs)


# ---- terrain ---------------------------------------------------------------------------------


def pad_edges(
    dem: NDArray, transform: Affine, crs: str, tiles: Sequence[tuple[int, int, int]]
) -> tuple[NDArray[np.float32], Affine]:
    """Extend a DEM (m) with its edge heights until it covers every (z, x, y) tile.

    Terrarium has no no-data value, so without this the DEM edge would drop to 0 m as a vertical
    wall. The extension is not terrain: the page paints it over (layer `dem_outside`).
    """
    ny, nx = dem.shape
    res = transform.a
    left, top = transform.c, transform.f
    boxes = [transform_bounds("EPSG:3857", crs, *T.tile_bounds_3857(z, x, y)) for z, x, y in tiles]
    need = max(
        0.0,
        left - min(b[0] for b in boxes),
        max(b[2] for b in boxes) - (left + res * nx),
        max(b[3] for b in boxes) - top,
        (top - res * ny) - min(b[1] for b in boxes),
    )
    n = math.ceil(need / res) + 2
    out = np.pad(np.asarray(dem, np.float32), n, mode="edge")
    return out, Affine(res, 0, left - n * res, 0, -res, top + n * res)


def terrain_tiles(dem: NDArray, transform: Affine, crs: str) -> tuple[dict, tuple, tuple[int, int]]:
    """Return ({(z, x, y): WebP Terrarium}, DEM bounds (deg), (minzoom, maxzoom))."""
    if not np.isfinite(dem).all():
        raise ValueError("the DEM holds NaN; Terrarium cannot encode no-data")
    bounds = T.raster_bounds_lonlat(dem.shape, transform, crs)
    maxzoom = T.native_maxzoom(DEM_RES_M, (bounds[1] + bounds[3]) / 2)
    keys = [(z, x, y) for z in range(MIN_ZOOM, maxzoom + 1) for x, y in T.tile_range(bounds, z)]
    padded, tr = pad_edges(dem, transform, crs, keys)
    out = {k: T.encode_webp(T.encode_terrarium(T.render_tile(padded, tr, crs, *k))) for k in keys}
    return out, bounds, (MIN_ZOOM, maxzoom)


# ---- drape -------------------------------------------------------------------------------------


def stretch_limits(rgb: NDArray, mask: NDArray[np.bool_]) -> tuple[float, float]:
    """Return one (low, high) reflectance range: 2-98 percentiles of R, G, B pooled over `mask`."""
    v = np.asarray(rgb)[:, mask]
    v = v[np.isfinite(v)]
    if not v.size:
        raise ValueError("no finite pixel to take the stretch from")
    lo, hi = np.percentile(v, STRETCH_PERCENTILES)
    return float(lo), float(hi)


def to_rgba(rgb: NDArray, lo: float, hi: float) -> NDArray[np.uint8]:
    """Return (y, x, 4) uint8 from (3, y, x) reflectance; alpha 0 where any band is NaN."""
    ok = np.isfinite(rgb).all(axis=0)
    scaled = np.clip((np.nan_to_num(rgb, nan=lo) - lo) / max(hi - lo, 1e-9), 0, 1)
    img = np.rint(scaled * 255).astype(np.uint8) * ok
    return np.dstack([*img, np.where(ok, 255, 0).astype(np.uint8)])


def drape_tiles(
    rgb: NDArray, transform: Affine, crs: str, lo: float, hi: float
) -> tuple[dict, tuple, tuple[int, int]]:
    """Return ({(z, x, y): lossless WebP RGBA}, bounds (deg), (minzoom, maxzoom))."""
    bounds = T.raster_bounds_lonlat(rgb.shape[1:], transform, crs)
    maxzoom = T.native_maxzoom(S2_RES_M, (bounds[1] + bounds[3]) / 2)
    out = {}
    for z in range(MIN_ZOOM, maxzoom + 1):
        for x, y in T.tile_range(bounds, z):
            tile = T.render_tile(rgb, transform, crs, z, x, y)
            if np.isfinite(tile).all(axis=0).any():
                out[(z, x, y)] = T.encode_webp(to_rgba(tile, lo, hi))
    return out, bounds, (MIN_ZOOM, maxzoom)


# ---- vectors -------------------------------------------------------------------------------------


def below_floor(
    year: NDArray, transform: Affine, crs: str, table: pd.DataFrame
) -> gpd.GeoDataFrame:
    """Return polygons of the components below the floor, checked against M1.7 patches.csv."""
    pid = P.anchor_pid(P.label_patches(year, 8, "year"))
    cells = {
        int(k): int(v) for k, v in zip(*np.unique(pid[pid > 0], return_counts=True), strict=True)
    }
    want = {int(r.pid): int(r.n_cells) for r in table.itertuples()}
    if cells != want:
        raise RuntimeError(
            "components of disturbance_year.tif do not match outputs/M1.7/patches.csv"
        )
    drop = table[~table.kept.astype(bool)]
    mask = np.where(np.isin(pid, drop.pid), pid, 0).astype(np.uint32)
    gdf = P.vectorise(mask, transform, crs)
    gdf = gdf.merge(drop[["pid", "year", "n_cells"]], on="pid", validate="1:1")
    if len(gdf) != len(drop) or int(gdf.n_cells.sum()) != int(drop.n_cells.sum()):
        raise RuntimeError("below-floor geometry count differs from patches.csv")
    return gdf.assign(year_from=gdf.year - 1, year_to=gdf.year)


def dem_outside(shape: tuple[int, int], transform: Affine, crs: str) -> gpd.GeoDataFrame:
    """Return the area around the DEM grid (out to the minzoom tiles) as one EPSG:4326 polygon."""
    ny, nx = shape
    left, top = transform.c, transform.f
    inner = shapely.segmentize(
        shapely.box(left, top + transform.e * ny, left + transform.a * nx, top), 100.0
    )
    inner = gpd.GeoSeries([inner], crs=crs).to_crs(4326).iloc[0]
    boxes = [
        transform_bounds("EPSG:3857", "EPSG:4326", *T.tile_bounds_3857(MIN_ZOOM, x, y))
        for x, y in T.tile_range(inner.bounds, MIN_ZOOM)
    ]
    outer = shapely.box(
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )
    return gpd.GeoDataFrame({"name": ["outside DEM"]}, geometry=[outer.difference(inner)], crs=4326)


def image_date_note(drape: dict[str, Any], low_by: Sequence[str]) -> str:
    """Return the legend line dating the drape against the patches' `low_by` dates (ISO)."""
    months = SEASONS[drape["season"]]
    when = (
        f"{calendar.month_abbr[months[0]]}–{calendar.month_abbr[months[-1]]} {drape['season_year']}"
    )
    inside = sum(d >= drape["first_date"] for d in low_by)
    after = "after every event"
    if inside:
        after = f"after the events, except {inside} openings first seen during these months"
    return (
        f"Image is {when}, {after}; earlier openings may have regrown or been replanted, "
        "so a green patch is not evidence the detection is wrong."
    )


def patch_index(patches: gpd.GeoDataFrame) -> list[dict[str, Any]]:
    """Return the popup attributes of the kept patches (M1.7 values unchanged; NaN -> None)."""
    rows = []
    for r in patches.sort_values(["year", "patch_id"]).to_dict("records"):
        row: dict[str, Any] = {}
        for k in INDEX_FIELDS:
            v = r[k]
            v = v.item() if isinstance(v, np.generic) else v
            row[k] = None if isinstance(v, float) and not math.isfinite(v) else v
        row["weak"] = row["patch_id"] in WEAK_PATCH_IDS
        rows.append(row)
    return rows


def year_colours(first: int, last: int) -> dict[str, str]:
    """Return {season-year: hex} from a discrete viridis over first..last (colour-blind safe)."""
    import matplotlib
    from matplotlib.colors import to_hex

    cols = matplotlib.colormaps["viridis"](np.linspace(0, 1, last - first + 1))
    return {str(y): to_hex(c) for y, c in zip(range(first, last + 1), cols, strict=True)}


# ---- build -----------------------------------------------------------------------------------


def check_size(viewer_dir: str | Path, limit_mb: float = SIZE_LIMIT_MB) -> int:
    """Return the total bytes under `viewer_dir`; raise if above `limit_mb` (1 MB = 1e6 bytes)."""
    total = sum(f.stat().st_size for f in Path(viewer_dir).rglob("*") if f.is_file())
    if total > limit_mb * 1e6:
        raise RuntimeError(f"{viewer_dir} is {total / 1e6:.1f} MB, above the {limit_mb} MB limit")
    return total


def build(
    outputs: str | Path = "outputs",
    dest: str | Path = "viewer/data",
    aoi: gpd.GeoDataFrame | None = None,
) -> dict[str, Any]:
    """Regenerate `dest` from outputs/M1.6-M1.8 (no network); return the manifest."""
    from highland.aoi import load_aoi
    from highland.inventory import aoi_inside_mask

    outputs, dest = Path(outputs), Path(dest)
    m16, m17, m18 = outputs / "M1.6", outputs / "M1.7", outputs / "M1.8"
    aoi = load_aoi() if aoi is None else aoi
    run17 = json.loads((m17 / "run_summary.json").read_text())
    run18 = json.loads((m18 / "run_summary.json").read_text())
    drape = run18["drape"]["chosen"]
    stem = f"s2_{drape['season_year']}_{drape['season']}"
    sources = {
        "M1.6/disturbance_year.tif": m16 / "disturbance_year.tif",
        "M1.7/patches.geojson": m17 / "patches.geojson",
        "M1.7/patches.csv": m17 / "patches.csv",
        "M1.7/run_summary.json": m17 / "run_summary.json",
        "M1.8/dem_glo30_buffered.tif": m18 / "dem_glo30_buffered.tif",
        f"M1.8/s2/{stem}_reflectance.tif": m18 / "s2" / f"{stem}_reflectance.tif",
        f"M1.8/s2/{stem}_obs.tif": m18 / "s2" / f"{stem}_obs.tif",
    }
    missing = [k for k, p in sources.items() if not p.exists()]
    if missing:
        raise FileNotFoundError(
            f"missing under {outputs}: {', '.join(missing)} (run viewer_run first?)"
        )

    if run17["patches"]["min_cells"] != MIN_CELLS:
        raise RuntimeError(
            f"M1.7 min_cells is {run17['patches']['min_cells']}; the ADR 0029 weak list holds for {MIN_CELLS}"
        )
    patches = gpd.read_file(sources["M1.7/patches.geojson"])
    absent = sorted(set(WEAK_PATCH_IDS) - set(patches.patch_id))
    if absent:
        raise RuntimeError(f"weakly supported patch ids not in patches.geojson: {absent}")
    table = pd.read_csv(sources["M1.7/patches.csv"])
    if sorted(table.pid[table.kept.astype(bool)]) != sorted(patches.pid):
        raise RuntimeError("patches.geojson and the kept rows of patches.csv differ")
    with rasterio.open(sources["M1.6/disturbance_year.tif"]) as src:
        year, ytr, ycrs = src.read(1), src.transform, str(src.crs)
    small = below_floor(year, ytr, ycrs, table)

    dest.mkdir(parents=True, exist_ok=True)
    for name in BUILD_FILES:
        (dest / name).unlink(missing_ok=True)

    dem, dtr, dcrs = _read_band(sources["M1.8/dem_glo30_buffered.tif"], "elevation_m")
    ttiles, tbounds, tzoom = terrain_tiles(dem, dtr, dcrs)
    T.write_raster_pmtiles(
        ttiles, dest / "terrain.pmtiles", TileType.WEBP, tbounds,
        {"name": "GLO-30 terrarium", "attribution": DEM_NOTICE},
    )  # fmt: skip

    refl = sources[f"M1.8/s2/{stem}_reflectance.tif"]
    rgb = np.stack([_read_band(refl, b)[0] for b in ("red", "green", "blue")])
    _, str_, scrs = _read_band(refl, "red")
    n_obs = _read_band(sources[f"M1.8/s2/{stem}_obs.tif"], "n_obs")[0]
    geobox = _geobox(n_obs.shape, str_, scrs)
    inside = aoi_inside_mask(aoi, geobox)
    lo, hi = stretch_limits(rgb, inside & (n_obs >= STRETCH_MIN_OBS))
    s2_credit = f"Contains modified Copernicus Sentinel data {drape['first_date'][:4]}"
    stiles, sbounds, szoom = drape_tiles(rgb, str_, scrs, lo, hi)
    T.write_raster_pmtiles(
        stiles, dest / "s2_truecolour.pmtiles", TileType.WEBP, sbounds,
        {"name": f"Sentinel-2 {drape['season']} {drape['season_year']}", "attribution": s2_credit},
    )  # fmt: skip

    cols = ["patch_id", "pid", "year", "year_from", "year_to", "geometry"]
    outside = dem_outside(dem.shape, dtr, dcrs)
    T.write_vector_pmtiles(
        {
            "patches": patches[cols],
            "below_floor": small[["pid", "year", "year_from", "year_to", "n_cells", "geometry"]],
            "aoi": aoi[["geometry"]].assign(name="AOI"),
            "dem_outside": outside,
        },
        dest / "vectors.pmtiles",
        MIN_ZOOM,
        szoom[1],
    )

    index = patch_index(patches)
    _write_json(dest / "patches_index.json", {"patches": index})

    first, last = run17["inputs"]["first_drop_year"], YEARS[-1]
    counts = {str(y): int(sum(r["year"] == y for r in index)) for y in range(first, last + 1)}

    def entry(name: str, **kw: Any) -> dict[str, Any]:
        p = dest / name
        return {"file": name, "bytes": p.stat().st_size, "sha256": _sha(p), **kw}

    share2 = drape["share_le2_obs"]
    n_old = sum(r["year"] <= DEM_LAST_FULL_LABEL for r in index)
    manifest = {
        "schema": SCHEMA,
        "title": TITLE,
        "footer": FOOTER,
        "default_exaggeration": EXAGGERATION_OPTIONS[0],
        "exaggeration_options": list(EXAGGERATION_OPTIONS),
        "bounds": [round(v, 6) for v in tbounds],
        "max_bounds": [round(float(v), 6) for v in outside.total_bounds],
        "aoi_bounds": [round(float(v), 6) for v in aoi.to_crs(4326).total_bounds],
        "years": {
            "first": first,
            "last": last,
            "counts": counts,
            "colours": year_colours(first, last),
        },
        "n_patches": len(index),
        "weak_patch_ids": list(WEAK_PATCH_IDS),
        "min_cells": MIN_CELLS,
        "files": {
            "terrain": entry(
                "terrain.pmtiles",
                type="raster-dem",
                encoding="terrarium",
                format="webp",
                minzoom=tzoom[0],
                maxzoom=tzoom[1],
                bounds=list(tbounds),
                attribution=DEM_NOTICE,
            ),
            "s2": entry(
                "s2_truecolour.pmtiles",
                type="raster",
                format="webp",
                minzoom=szoom[0],
                maxzoom=szoom[1],
                bounds=list(sbounds),
                attribution=s2_credit,
            ),
            "vectors": entry(
                "vectors.pmtiles",
                type="vector",
                format="mvt",
                minzoom=MIN_ZOOM,
                maxzoom=szoom[1],
                layers=["patches", "below_floor", "aoi", "dem_outside"],
            ),
            "patches_index": entry("patches_index.json", type="json"),
        },
        "drape": {
            **{
                k: drape[k]
                for k in (
                    "season",
                    "season_year",
                    "first_date",
                    "last_date",
                    "n_acquisitions",
                    "share_le2_obs",
                    "share_zero_obs",
                )
            },
            "stretch_reflectance": [round(lo, 4), round(hi, 4)],
            "stretch_percentiles": list(STRETCH_PERCENTILES),
        },
        "hillshade": HILLSHADE,
        "legends": {
            "s2": {
                "title": f"Sentinel-2 true colour, {drape['season']} {drape['season_year']}",
                "notes": [
                    image_date_note(drape, patches.low_by.astype(str).tolist()),
                    f"Median of {drape['n_acquisitions']} dates, {drape['first_date']} to {drape['last_date']}: it mixes months of vegetation change.",
                    f"Display stretch {lo:.3f} to {hi:.3f} reflectance, the same for red, green and blue.",
                    f"Transparent: no clear observation. {share2:.2%} of AOI pixels have 2 or fewer.",
                ],
            },
            "hillshade": {
                "title": "Hillshade",
                "notes": [
                    f"Light from {HILLSHADE['direction_deg']} degrees, {HILLSHADE['altitude_deg']} degrees high; not the sun of any image date.",
                    "Grey surround: outside the elevation data. Heights are metres above EGM2008.",
                    f"Surface model (TanDEM-X, {DEM_ACQUIRED}): canopy is included, so stands opened since can still look raised.",
                    f"{n_old} patches labelled {first} to {DEM_LAST_FULL_LABEL} were opened before or during those acquisitions.",
                ],
            },
            "patches": {
                "title": f"Patches of {MIN_CELLS} cells or more, by season-year label",
                "notes": [
                    "The event is in the label year or the year before.",
                    "Neighbouring years look alike: read the year in the popup or the list.",
                    "Solid outline in the year colour; dashed: weakly supported, check before relying on it (ADR 0029).",
                    "Severe NBR drops only (stand-replacing or burn-type); thinning is not mapped.",
                ],
            },
            "below_floor": {
                "title": f"Below the {MIN_CELLS}-cell floor ({len(small)} components)",
                "notes": [
                    "Grey outline. Not shown to be false (ADR 0028). Not in the year counts."
                ],
            },
            "aoi": {"title": "Area of interest", "notes": ["Dashed outline."]},
        },
        "about": [
            DEM_NOTICE,
            DEM_LIABILITY,
            s2_credit + ".",
            "Grey around the terrain is outside the elevation data.",
            "Privacy: no tracking and no cookies. The page loads MapLibre GL JS and PMTiles from unpkg.com, which sees your IP address.",
        ],
        "libraries": [
            {
                "name": name,
                "version": version,
                "files": [{"url": u, "sha256": s} for u, s in VENDOR.items() if f"/{name}@" in u],
            }
            for name, version in (("maplibre-gl", MAPLIBRE_VERSION), ("pmtiles", PMTILES_VERSION))
        ],
        "sources": {k: _sha(p) for k, p in sources.items()},
    }
    manifest["files_bytes"] = sum(f["bytes"] for f in manifest["files"].values())
    _write_json(dest / "manifest.json", manifest)
    total = check_size(dest.parent if (dest.parent / "index.html").exists() else dest)
    # sizes for the record (ADR 0033); not read back by any build
    run18["viewer_size"] = {
        "data_bytes": sum((dest / n).stat().st_size for n in BUILD_FILES),
        "viewer_bytes": total,
    }
    (m18 / "run_summary.json").write_text(json.dumps(run18, indent=1, sort_keys=True) + "\n")
    log.info("viewer: %.2f MB", total / 1e6)
    return manifest


def _geobox(shape: tuple[int, int], transform: Affine, crs: str) -> Any:
    from odc.geo.geobox import GeoBox

    return GeoBox(shape, transform, crs)


# ---- local server and vendor cache -----------------------------------------------------------


class RangeHandler(SimpleHTTPRequestHandler):
    """SimpleHTTPRequestHandler that also answers single HTTP Range requests (bytes)."""

    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".mjs": "text/javascript",
        ".js": "text/javascript",
        ".pmtiles": "application/octet-stream",
    }

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        log.debug(format, *args)

    def send_head(self):  # type: ignore[override]
        """Answer a satisfiable Range with 206, an unsatisfiable one with 416, else serve whole."""
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        path = Path(self.translate_path(self.path))
        if not m or not any(m.groups()) or not path.is_file():
            return super().send_head()
        size = path.stat().st_size
        first, last = m.groups()
        if first:
            start, end = int(first), min(int(last), size - 1) if last else size - 1
        else:
            start, end = max(size - int(last), 0), size - 1
        if start > end or start >= size:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        with path.open("rb") as f:
            f.seek(start)
            body = f.read(end - start + 1)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(str(path)))
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        return BytesIO(body)


def make_server(directory: str | Path = "viewer", port: int = 8000) -> ThreadingHTTPServer:
    """Return a localhost static server for `directory` with Range support (port 0 = any free)."""
    handler = partial(RangeHandler, directory=str(directory))
    return ThreadingHTTPServer(("127.0.0.1", port), handler)


def serve(directory: str | Path = "viewer", port: int = 8000) -> None:
    """Serve `directory` on http://127.0.0.1:port until interrupted."""
    with make_server(directory, port) as srv:
        print(f"serving {directory} on http://127.0.0.1:{srv.server_port}/ (Ctrl-C stops)")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass


def vendor_cache() -> Path:
    """Return the vendor cache folder (HIGHLAND_VENDOR_CACHE, else .cache/viewer-vendor)."""
    env = os.environ.get("HIGHLAND_VENDOR_CACHE")
    return Path(env) if env else Path(__file__).resolve().parents[2] / ".cache" / "viewer-vendor"


def vendor_path(cache: Path, url: str) -> Path:
    """Return the cache file of one pinned URL."""
    return cache / url.removeprefix("https://unpkg.com/").replace("/", "_")


def fetch_vendor(cache: str | Path | None = None) -> dict[str, Path]:
    """Download the pinned CDN files (network) and check their sha256; return {url: path}."""
    cache = Path(cache) if cache else vendor_cache()
    cache.mkdir(parents=True, exist_ok=True)
    out = {}
    for url, sha in VENDOR.items():
        path = vendor_path(cache, url)
        if not path.exists():
            with urllib.request.urlopen(url, timeout=60) as r:
                data = r.read()
            if hashlib.sha256(data).hexdigest() != sha:
                raise RuntimeError(f"sha256 mismatch for {url}")
            path.write_bytes(data)
        if _sha(path) != sha:
            raise RuntimeError(f"sha256 mismatch for cached {path}")
        out[url] = path
    return out


def main(argv: list[str] | None = None) -> int:
    """Run `build`, `serve` or `vendor` from the repository root; return the exit code."""
    ap = argparse.ArgumentParser(prog="python -m highland.viewer", description=__doc__)
    ap.add_argument("command", choices=("build", "serve", "vendor"))
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    if args.command == "build":
        build()
    elif args.command == "serve":
        serve(port=args.port)
    else:
        for url, path in fetch_vendor().items():
            print(f"{url} -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
