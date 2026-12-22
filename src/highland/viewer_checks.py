"""Check the built viewer tiles against their sources; write the results to outputs/M1.8/.

`python -m highland.viewer_checks` (offline; run after `python -m highland.viewer build`). Display
checks only: no number here is a measurement of the ground.
"""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from affine import Affine
from numpy.typing import NDArray
from PIL import Image
from pmtiles.reader import MmapSource, Reader
from pyproj import Transformer
from scipy import ndimage

from highland import tiles as T
from highland import viewer as V

log = logging.getLogger(__name__)

LAKE_HEIGHTS_M = (1244.0, 1231.5)  # the two flattened lakes of ADR 0016


def read_tiles(path: Path) -> dict[tuple[int, int, int], NDArray[np.uint8]]:
    """Return {(z, x, y): RGBA image} of every tile addressed in a raster PMTiles file."""
    out = {}
    with path.open("rb") as f:
        reader = Reader(MmapSource(f))
        header = reader.header()
        for z in range(header["min_zoom"], header["max_zoom"] + 1):
            bounds = tuple(header[f"{k}_e7"] / 1e7 for k in ("min_lon", "min_lat"))
            bounds += tuple(header[f"{k}_e7"] / 1e7 for k in ("max_lon", "max_lat"))
            for x, y in T.tile_range(bounds, z):
                data = reader.get(z, x, y)
                if data is not None:
                    out[(z, x, y)] = np.asarray(Image.open(io.BytesIO(data)).convert("RGBA"))
    return out


def pixel_coords(z: int, x: int, y: int, crs: str) -> tuple[NDArray, NDArray]:
    """Return (easting, northing) in `crs` (m) of the 256 x 256 pixel centres of one tile."""
    west, south, east, north = T.tile_bounds_3857(z, x, y)
    step = (east - west) / T.TILE_SIZE
    mx = west + (np.arange(T.TILE_SIZE) + 0.5) * step
    my = north - (np.arange(T.TILE_SIZE) + 0.5) * step
    gx, gy = np.meshgrid(mx, my)
    return Transformer.from_crs("EPSG:3857", crs, always_xy=True).transform(gx, gy)


def exact_bilinear(
    arr: NDArray, transform: Affine, east: NDArray, north: NDArray
) -> NDArray[np.float64]:
    """Bilinear sample of a north-up (y, x) grid at points (m); NaN outside its cell centres."""
    col = (east - transform.c) / transform.a - 0.5
    row = (north - transform.f) / transform.e - 0.5
    ny, nx = arr.shape
    ok = (row >= 0) & (row <= ny - 1) & (col >= 0) & (col <= nx - 1)
    out = np.full(east.shape, np.nan)
    out[ok] = ndimage.map_coordinates(arr.astype(np.float64), [row[ok], col[ok]], order=1)
    return out


def terrain_check(dem: NDArray, transform: Affine, crs: str, path: Path) -> pd.DataFrame:
    """Return per zoom the decoded-tile errors (m): against the renderer and exact bilinear."""
    decoded = read_tiles(path)
    padded, ptr = V.pad_edges(dem, transform, crs, list(decoded))
    renderer: dict[int, list] = {}
    exact: dict[int, list] = {}
    for (z, x, y), rgb in decoded.items():
        h = T.decode_terrarium(rgb[..., :3])
        renderer.setdefault(z, []).append(
            np.abs(h - T.render_tile(padded, ptr, crs, z, x, y)).max()
        )
        err = np.abs(h - exact_bilinear(dem, transform, *pixel_coords(z, x, y, crs)))
        exact.setdefault(z, []).append(err[np.isfinite(err)])
    rows = []
    for z in sorted(exact):
        e = np.concatenate(exact[z])
        rows.append(
            {
                "zoom": z,
                "tiles": len(exact[z]),
                "max_abs_vs_build_renderer_m": float(max(renderer[z])),
                "n_pixels_in_dem": int(e.size),
                "median_abs_vs_exact_bilinear_m": float(np.median(e)),
                "max_abs_vs_exact_bilinear_m": float(e.max()),
            }
        )
    return pd.DataFrame(rows)


def drape_check(
    rgb: NDArray, transform: Affine, crs: str, lo: float, hi: float, path: Path
) -> pd.DataFrame:
    """Return per zoom the largest difference (DN, 0-255) between stored and re-rendered tiles."""
    worst: dict[int, list[int]] = {}
    for (z, x, y), img in read_tiles(path).items():
        fresh = V.to_rgba(T.render_tile(rgb, transform, crs, z, x, y), lo, hi)
        diff = np.abs(img.astype(np.int16) - fresh.astype(np.int16))
        worst.setdefault(z, []).append(int(diff.max()))
    return pd.DataFrame(
        [
            {"zoom": z, "tiles": len(v), "max_abs_vs_fresh_render_dn": max(v)}
            for z, v in sorted(worst.items())
        ]
    )


def vector_check(patches_path: Path, tiles_path: Path, crs: str = "EPSG:32644") -> pd.DataFrame:
    """Return the largest distance (m) of an original patch vertex from its decoded boundary."""
    import geopandas as gpd
    import pyogrio
    import shapely

    original = gpd.read_file(patches_path).to_crs(crs)
    decoded = pyogrio.read_dataframe(tiles_path, layer="patches").to_crs(crs)
    worst = 0.0
    for row in original.itertuples():
        pieces = decoded[decoded.patch_id == row.patch_id].geometry
        if pieces.empty:
            raise RuntimeError(f"patch {row.patch_id} is missing from {tiles_path.name}")
        edge = shapely.union_all(pieces.make_valid().values).boundary
        points = shapely.points(shapely.get_coordinates(row.geometry))
        worst = max(worst, float(shapely.distance(points, edge).max()))
    return pd.DataFrame(
        [{"layer": "patches", "n_patches": len(original), "max_vertex_displacement_m": worst}]
    )


def lake_figure(
    dem: NDArray, dtr: Affine, rgb: NDArray, str_: Affine, crs: str, hi: float, path: Path
) -> None:
    """Draw each ADR 0016 lake's flat DEM core over the drape in EPSG:3857 (900 m windows)."""
    import matplotlib

    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt
    from rasterio.warp import Resampling, reproject

    flat = (ndimage.maximum_filter(dem, 3) - ndimage.minimum_filter(dem, 3)) < 0.05
    labels, n = ndimage.label(flat)
    half, res = 450, 5
    size = 2 * half // res
    to3857 = Transformer.from_crs(crs, "EPSG:3857", always_xy=True)
    fig, axes = plt.subplots(1, len(LAKE_HEIGHTS_M), figsize=(10, 5.2), layout="constrained")
    for ax, height in zip(axes, LAKE_HEIGHTS_M, strict=True):
        cores = [i for i in range(1, n + 1) if abs(np.median(dem[labels == i]) - height) < 0.6]
        if not cores:
            raise RuntimeError(f"no flat DEM core at {height} m")
        core = labels == max(cores, key=lambda i: (labels == i).sum())
        rows, cols = np.nonzero(core)
        mx, my = to3857.transform(*(dtr * (cols.mean() + 0.5, rows.mean() + 0.5)))
        grid = Affine(res, 0, mx - half, 0, -res, my + half)

        def warp(src: NDArray, tr: Affine, grid: Affine = grid) -> NDArray:
            out = np.full((*src.shape[:-2], size, size), np.nan, np.float32)
            reproject(
                src.astype(np.float32),
                out,
                src_transform=tr,
                src_crs=crs,
                dst_transform=grid,
                dst_crs="EPSG:3857",
                resampling=Resampling.bilinear,
                src_nodata=np.nan,
                dst_nodata=np.nan,
            )
            return out

        ax.imshow(np.nan_to_num(np.clip(warp(rgb, str_) / hi, 0, 1), nan=1).transpose(1, 2, 0))
        ax.contour(warp(core, dtr), levels=[0.5], colors="#E69F00", linewidths=2)
        ax.set_title(f"lake at {height} m: DEM flat core (orange)", fontsize=10)
        ax.set_axis_off()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def run(root: Path, data: Path | None = None) -> dict[str, Any]:
    """Write the three check tables and the lake figure into root/outputs/M1.8."""
    import rasterio

    from highland.aoi import load_aoi
    from highland.inventory import aoi_inside_mask

    out = root / "outputs" / "M1.8"
    data = data or root / "viewer" / "data"
    drape = json.loads((out / "run_summary.json").read_text())["drape"]["chosen"]
    stem = out / "s2" / f"s2_{drape['season_year']}_{drape['season']}"
    with rasterio.open(out / "dem_glo30_buffered.tif") as src:
        dem, dtr, dcrs = src.read(1), src.transform, str(src.crs)
    with rasterio.open(f"{stem}_reflectance.tif") as src:
        names = list(src.descriptions)
        rgb = np.stack([src.read(names.index(b) + 1) for b in ("red", "green", "blue")])
        str_, scrs = src.transform, str(src.crs)
    with rasterio.open(f"{stem}_obs.tif") as src:
        n_obs = src.read(list(src.descriptions).index("n_obs") + 1)
    inside = aoi_inside_mask(load_aoi(), V._geobox(n_obs.shape, str_, scrs))
    lo, hi = V.stretch_limits(rgb, inside & (n_obs >= V.STRETCH_MIN_OBS))
    terrain = terrain_check(dem, dtr, dcrs, data / "terrain.pmtiles")
    terrain.to_csv(out / "terrain_tile_check.csv", index=False)
    s2 = drape_check(rgb, str_, scrs, lo, hi, data / "s2_truecolour.pmtiles")
    s2.to_csv(out / "drape_tile_check.csv", index=False)
    vectors = vector_check(root / "outputs" / "M1.7" / "patches.geojson", data / "vectors.pmtiles")
    vectors.to_csv(out / "vector_tile_check.csv", index=False)
    lake_figure(dem, dtr, rgb, str_, scrs, hi, out / "lake_alignment.png")
    return {"terrain": terrain, "drape": s2, "vectors": vectors}


def main() -> int:
    """Run the checks from the repository root; return the exit code."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    for name, table in run(Path(".")).items():
        print(f"{name}\n{table.to_string(index=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
