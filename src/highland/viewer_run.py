# ruff: noqa: E501
"""Scripted M1.8 inputs for the web viewer (outputs/M1.8/). Needs the network.

`python -m highland.viewer_run [--force]` writes the buffered GLO-30 DEM (ADR 0030) and composites
the candidate Sentinel-2 drape windows, then picks one by the amended D2 rule (ADR 0031).
It also measures the mix of dates around each 2026 `low_by` and AWS Terrarium minus GLO-30
(cached tiles; skipped when offline and not cached).
`highland.viewer.build()` reads these files and never touches the network.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import multiprocessing
import resource
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from highland import composites as C
from highland import stac
from highland import terrain as T
from highland.inventory import _window_span, aoi_hash, aoi_inside_mask
from highland.patches_run import export_environment, stage

log = logging.getLogger(__name__)

SCHEMA = 2
TERRARIUM_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
TERRARIUM_ZOOM = 13
AS_OF = date(2026, 12, 22)  # windows ending before this date are "complete" (ADR 0031)
DEM_BUFFER_M = 1200.0  # ADR 0015 buffer
GRID_SEARCH = ("2023-06-01", "2023-06-12")  # one short search that fixes the M1.2 10 m grid
DEM_FILE = "dem_glo30_buffered.tif"


def median_date(dates: Sequence[date]) -> date:
    """Return the median of acquisition dates (the lower middle day for an even count)."""
    s = sorted(d.toordinal() for d in dates)
    return date.fromordinal((s[(len(s) - 1) // 2] + s[len(s) // 2]) // 2)


def candidate_windows(last_low_by: date, as_of: date = AS_OF) -> list[tuple[str, int]]:
    """Return complete (season, season-year) windows that end after `last_low_by` (dates)."""
    out = []
    for sy in range(last_low_by.year, as_of.year + 2):
        for season, months in C.SEASONS.items():
            _, end = _window_span(months, sy)
            if last_low_by < end < as_of:
                out.append((season, sy))
    return sorted(out, key=lambda w: _window_span(C.SEASONS[w[0]], w[1])[1])


def choose_window(candidates: Sequence[dict[str, Any]], last_low_by: date) -> dict[str, Any]:
    """Return the candidate with the lowest share_le2_obs (0-1) among those after `last_low_by`.

    Each candidate holds `median_date` (ISO), `end` (ISO) and `share_le2_obs`. "After" means the
    window's median scene date is later than the last patch's `low_by`; ties go to the later end.
    """
    ok = [c for c in candidates if date.fromisoformat(c["median_date"]) > last_low_by]
    if not ok:
        raise RuntimeError(f"no complete window has a median scene date after {last_low_by}")
    return min(ok, key=lambda c: (c["share_le2_obs"], -date.fromisoformat(c["end"]).toordinal()))


def last_kept_low_by(root: Path) -> date:
    """Return the latest `low_by` date over the kept patches of outputs/M1.7/patches.csv."""
    t = pd.read_csv(root / "outputs" / "M1.7" / "patches.csv")
    return date.fromisoformat(max(t.loc[t.kept, "low_by"]))


def low_by_mix(
    valid: NDArray[np.bool_],
    dates: Sequence[date],
    patch: NDArray[np.bool_],
    inside: NDArray[np.bool_],
    low_by: date,
) -> dict[str, float]:
    """Count clear observations on or before `low_by` against after it.

    `valid` is (time, y, x); `patch` and `inside` (AOI) are (y, x). Returns the patch medians
    (counts per pixel) and the AOI share (0-1) of all clear observations dated <= `low_by`.
    """
    early = np.array([d <= low_by for d in dates])
    before = valid[early].sum(axis=0)
    after = valid[~early].sum(axis=0)
    total = before[inside].sum() + after[inside].sum()
    return {
        "median_obs_on_or_before": float(np.median(before[patch])),
        "median_obs_after": float(np.median(after[patch])),
        "aoi_weight_share_on_or_before": float(before[inside].sum() / total),
    }


def clear_weighted_median_date(
    valid: NDArray[np.bool_], dates: Sequence[date], inside: NDArray[np.bool_]
) -> date:
    """Return the date by which half of the AOI's clear observations (time, y, x) had been made."""
    order = np.argsort([d.toordinal() for d in dates])
    weight = np.array([valid[i][inside].sum() for i in order], dtype=np.float64)
    k = int(np.searchsorted(np.cumsum(weight), weight.sum() / 2))
    return dates[int(order[k])]


def _composite_one(items: list, aoi: Any, season: str, sy: int, out: Path, fine: Any) -> dict:
    """Composite one window in this (fresh) process; return its seconds and peak RSS (MB)."""
    t0 = time.time()
    C.composite_window(items, aoi, season, sy, out, geobox=fine, force=True)
    return {
        "seconds": round(time.time() - t0, 1),
        "maxrss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0),
    }


def _masks(out: Path, season: str, sy: int) -> tuple[NDArray[np.bool_], list[date]]:
    valid, ids = C.unpack_clear_masks(C._paths(out / "s2", season, sy)["masks"])
    return valid, [date.fromisoformat(i.rsplit("_", 1)[1]) for i in ids]


def dem_stage(out: Path, aoi: Any) -> dict[str, Any]:
    """Write the GLO-30 DEM (m above EGM2008, float32) on the ADR 0015 buffered 30 m grid."""
    from highland.io import write_cog

    fine = stac.s2_10m_geobox(aoi, *GRID_SEARCH)
    box = T.nested_geobox(fine, 3, buffer_m=DEM_BUFFER_M)
    dem = T.load_cop_dem(aoi, box).values
    write_cog(
        dem,
        out / DEM_FILE,
        box.affine,
        "EPSG:32644",
        float("nan"),
        descriptions=["elevation_m"],
        tags={"note": "Copernicus GLO-30 DSM, EGM2008, bilinear, ADR 0015 buffered grid"},
    )
    return {"shape": list(dem.shape), "min_m": float(dem.min()), "max_m": float(dem.max())}


def drape_stage(out: Path, aoi: Any, last_low_by: date) -> dict[str, Any]:
    """Composite every candidate window (M1.2 layout, out/s2/) and apply the D2 rule."""
    fine = stac.s2_10m_geobox(aoi, *GRID_SEARCH)
    one = timedelta(days=1)
    rows = []
    for season, sy in candidate_windows(last_low_by):
        start, end = _window_span(C.SEASONS[season], sy)
        items, _ = stac.dedupe_s2(
            stac.search_items(stac.S2_COLLECTION, aoi, str(start - one), str(end + one), None)
        )
        groups = C.window_groups(items, season, sy)
        dates = [date.fromisoformat(k.rsplit("_", 1)[1]) for k in groups]
        med = median_date(dates) if dates else None
        if med is None or med <= last_low_by:
            log.info("%s %d: median scene date %s, not after %s", season, sy, med, last_low_by)
            continue
        # a fresh process per window, so that its peak memory is its own
        ctx = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(max_workers=1, mp_context=ctx) as pool:
            cost = pool.submit(_composite_one, items, aoi, season, sy, out / "s2", fine).result()
        valid, obs_dates = _masks(out, season, sy)
        inside = aoi_inside_mask(aoi, fine)
        meta = json.loads(C._paths(out / "s2", season, sy)["meta"].read_text())
        s = meta["summary"]
        row = {
            "season": season,
            "season_year": sy,
            "start": str(start),
            "end": str(end),
            "median_date": str(med),
            "first_date": str(min(dates)),
            "last_date": str(max(dates)),
            "n_acquisitions": len(groups),
            "share_le2_obs": s["share_le2_obs"],
            "share_zero_obs": s["share_zero_obs"],
            "items_hash": C.items_hash([i for g in groups.values() for i in g]),
            "clear_weighted_median_date": str(clear_weighted_median_date(valid, obs_dates, inside)),
            **cost,
        }
        log.info(
            "candidate %s %d: %d acquisitions, share <= 2 obs %.4f, share 0 obs %.5f",
            season,
            sy,
            row["n_acquisitions"],
            row["share_le2_obs"],
            row["share_zero_obs"],
        )
        rows.append(row)
    chosen = choose_window(rows, last_low_by)
    log.info("drape window: %s %d", chosen["season"], chosen["season_year"])
    return {
        "last_low_by": str(last_low_by),
        "as_of": str(AS_OF),
        "candidates": rows,
        "chosen": chosen,
    }


def mix_stage(out: Path, root: Path, aoi: Any, drape: dict[str, Any]) -> dict[str, Any]:
    """Write lowby_mix.csv: clear observations around `low_by` for patches it falls inside."""
    import geopandas as gpd
    from rasterio.features import rasterize

    season, sy = drape["chosen"]["season"], drape["chosen"]["season_year"]
    start = date.fromisoformat(drape["chosen"]["start"])
    valid, dates = _masks(out, season, sy)
    fine = stac.s2_10m_geobox(aoi, *GRID_SEARCH)
    inside = aoi_inside_mask(aoi, fine)
    patches = gpd.read_file(root / "outputs" / "M1.7" / "patches.geojson").to_crs(fine.crs)
    rows = []
    for r in patches.itertuples():
        low = date.fromisoformat(str(r.low_by)[:10])
        if low < start:
            continue
        cells = rasterize(
            [(r.geometry, 1)], out_shape=fine.shape, transform=fine.affine, dtype="uint8"
        ).astype(bool)
        rows.append(
            {
                "patch_id": r.patch_id,
                "low_by": str(low),
                "window": f"{season} {sy}",
                "n_pixels_10m": int(cells.sum()),
                **low_by_mix(valid, dates, cells, inside, low),
            }
        )
    pd.DataFrame(rows).to_csv(out / "lowby_mix.csv", index=False)
    return {"rows": rows}


def terrain_compare(out: Path, aoi: Any) -> dict[str, Any] | None:
    """Write srtm_minus_glo30.csv (m, AOI, z13 pixels); None if tiles are unreachable."""
    import geopandas as gpd
    from affine import Affine
    from PIL import Image
    from rasterio.features import rasterize

    from highland import tiles

    cache = out / "terrarium_aws"
    cache.mkdir(parents=True, exist_ok=True)
    bounds = tuple(float(v) for v in aoi.to_crs(4326).total_bounds)
    keys = tiles.tile_range(bounds, TERRARIUM_ZOOM)
    paths = {(x, y): cache / f"{TERRARIUM_ZOOM}_{x}_{y}.png" for x, y in keys}
    for (x, y), path in paths.items():
        if path.exists():
            continue
        try:
            url = TERRARIUM_URL.format(z=TERRARIUM_ZOOM, x=x, y=y)
            with urllib.request.urlopen(url, timeout=60) as r:
                path.write_bytes(r.read())
        except (urllib.error.URLError, TimeoutError) as exc:
            log.warning("AWS Terrarium not reachable (%s); comparison skipped", exc)
            return None
    import rasterio

    with rasterio.open(out / DEM_FILE) as src:
        dem, tr, crs = src.read(1), src.transform, str(src.crs)
    area = gpd.GeoSeries(aoi.geometry, crs=aoi.crs).to_crs(3857)
    diffs = []
    for (x, y), path in paths.items():
        rgb = np.asarray(Image.open(path).convert("RGB"))
        glo = tiles.render_tile(dem, tr, crs, TERRARIUM_ZOOM, x, y)
        west, south, east, north = tiles.tile_bounds_3857(TERRARIUM_ZOOM, x, y)
        grid = Affine((east - west) / 256, 0, west, 0, -(north - south) / 256, north)
        mask = rasterize(
            [(g, 1) for g in area], out_shape=(256, 256), transform=grid, dtype="uint8"
        ).astype(bool)
        d = (tiles.decode_terrarium(rgb) - glo)[mask]
        diffs.append(d[np.isfinite(d)])
    v = np.concatenate(diffs)
    q = np.percentile(v, [1, 5, 50, 95, 99])
    row = {
        "quantity": "AWS Terrarium (SRTM) minus GLO-30, m",
        "zoom": TERRARIUM_ZOOM,
        "n_pixels": int(v.size),
        "mean": float(v.mean()),
        "sd": float(v.std()),
        "p1": float(q[0]),
        "p5": float(q[1]),
        "median": float(q[2]),
        "p95": float(q[3]),
        "p99": float(q[4]),
        "max_abs": float(np.abs(v).max()),
    }
    pd.DataFrame([row]).to_csv(out / "srtm_minus_glo30.csv", index=False)
    row["tiles_sha256"] = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths.values()
    }
    return row


README = """# outputs/M1.8: web viewer inputs

Made by `python -m highland.viewer_run` (network: Planetary Computer). `highland.viewer.build()`
turns these files and `outputs/M1.6`, `outputs/M1.7` into `viewer/data/`.

- `{dem}`: Copernicus GLO-30 DSM, m above EGM2008, ADR 0015 buffered 30 m grid ({shape} cells,
  {zmin:.1f} to {zmax:.1f} m).
- `s2/`: candidate drape windows, M1.2 layout. Display only; no indices are computed from the
  median bands (ADR 0013).
- Drape window (ADR 0031): **{season} {sy}**, the lowest share of AOI pixels with 2 or fewer clear
  observations among complete windows (ending before {as_of}) whose median scene date is after the
  last kept patch's `low_by` ({low}).

| window | acquisitions | median scene date | share <= 2 obs | share 0 obs |
|---|---|---|---|---|
{rows}

The median scene date is over all acquisitions, including those with no clear pixel; the
clear-weighted median of the chosen window is {weighted}. Cost per window (fresh process): {costs}.

- `lowby_mix.csv`: clear observations on or before `low_by` against after, for patches first seen
  inside the chosen window.
- `srtm_minus_glo30.csv`: {srtm}
- `window_candidates.csv`: the candidate windows and the FIM 2025 composite of M1.6.
- `terrain_tile_check.csv`, `drape_tile_check.csv`, `vector_tile_check.csv`, `lake_alignment.png`:
  written by
  `python -m highland.viewer_checks` after the build.

Environment: `environment.explicit.txt` ({env}). rasterio {rio}, GDAL {gdal}, PROJ {proj},
odc-stac {odc}, odc-geo {geo}.
"""


def window_row(out_dir: Path, season: str, sy: int, inside: NDArray[np.bool_]) -> dict[str, Any]:
    """Return acquisitions, median date and clear-observation shares (0-1) of a written window."""
    import rasterio

    paths = C._paths(out_dir, season, sy)
    meta = json.loads(paths["meta"].read_text())
    with rasterio.open(paths["obs"]) as src:
        n = src.read(list(src.descriptions).index("n_obs") + 1)[inside]
    dates = [date.fromisoformat(x["acq_id"].rsplit("_", 1)[1]) for x in meta["scenes"]]
    return {
        "window": f"{season} {sy}",
        "n_acquisitions": len(dates),
        "median_scene_date": str(median_date(dates)),
        "median_clear_obs": float(np.median(n)),
        "share_le2_obs": float((n <= C.THIN_MAX_OBS).mean()),
        "share_zero_obs": float((n == 0).mean()),
    }


def window_table(root: Path, out: Path, aoi: Any, drape: dict[str, Any]) -> list[dict[str, Any]]:
    """Write window_candidates.csv: the candidates and the FIM 2025 composite of M1.6."""
    fine = stac.s2_10m_geobox(aoi, *GRID_SEARCH)
    inside = aoi_inside_mask(aoi, fine)
    rows = [
        {**window_row(out / "s2", r["season"], r["season_year"], inside), "candidate": True}
        for r in drape["candidates"]
    ]
    old = root / "outputs" / "M1.6" / "s2_windows"
    if C._paths(old, "FIM", 2025)["obs"].exists():
        rows.append({**window_row(old, "FIM", 2025, inside), "candidate": False})
    pd.DataFrame(rows).to_csv(out / "window_candidates.csv", index=False)
    return rows


def readme_stage(
    out: Path,
    dem: dict[str, Any],
    drape: dict[str, Any],
    mix: dict[str, Any],
    srtm: dict[str, Any] | None,
    windows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Write README.md, run_summary.json and the environment export."""
    from importlib.metadata import version

    import rasterio

    env = export_environment(out / "environment.explicit.txt")
    versions = {
        "rasterio": rasterio.__version__,
        "gdal": rasterio.__gdal_version__,
        "proj": rasterio.__proj_version__,
        "odc-stac": version("odc-stac"),
        "odc-geo": version("odc-geo"),
    }
    c = drape["chosen"]
    rows = "\n".join(
        f"| {r['season']} {r['season_year']} | {r['n_acquisitions']} | {r['median_date']} | "
        f"{r['share_le2_obs']:.2%} | {r['share_zero_obs']:.3%} |"
        for r in drape["candidates"]
    )
    (out / "README.md").write_text(
        README.format(
            dem=DEM_FILE,
            shape=" x ".join(map(str, dem["shape"])),
            zmin=dem["min_m"],
            zmax=dem["max_m"],
            season=c["season"],
            sy=c["season_year"],
            as_of=drape["as_of"],
            low=drape["last_low_by"],
            rows=rows,
            weighted=c["clear_weighted_median_date"],
            costs=", ".join(
                f"{r['season']} {r['season_year']} {r['seconds']:.0f} s at {r['maxrss_mb']} MB"
                for r in drape["candidates"]
            ),
            srtm="AWS Terrarium minus GLO-30 over the AOI."
            if srtm
            else "not written (tiles unreachable and not cached).",
            env=env,
            rio=versions["rasterio"],
            gdal=versions["gdal"],
            proj=versions["proj"],
            odc=versions["odc-stac"],
            geo=versions["odc-geo"],
        )
    )
    summary = {
        "schema": SCHEMA,
        "dem": dem,
        "drape": drape,
        "low_by_mix": mix,
        "srtm_minus_glo30": srtm,
        "window_table": windows,
        "versions": versions,
    }
    (out / "run_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    return summary


def run(root: Path, force: bool = False) -> dict[str, Any]:
    """Run the dem, drape and readme stages into root/outputs/M1.8; return the run summary."""
    from highland.aoi import load_aoi

    out = root / "outputs" / "M1.8"
    out.mkdir(parents=True, exist_ok=True)
    aoi = load_aoi()
    low = last_kept_low_by(root)
    base = {"schema": SCHEMA, "aoi": aoi_hash(aoi), "grid_search": list(GRID_SEARCH)}
    dem = stage(
        out,
        "dem",
        {**base, "buffer_m": DEM_BUFFER_M},
        lambda: dem_stage(out, aoi),
        (DEM_FILE,),
        force,
    )
    drape = stage(
        out,
        "drape",
        {**base, "as_of": str(AS_OF), "last_low_by": str(low)},
        lambda: drape_stage(out, aoi, low),
        ("s2",),
        force,
    )
    mix = stage(
        out,
        "mix",
        {**base, "items": drape["chosen"]["items_hash"]},
        lambda: mix_stage(out, root, aoi, drape),
        ("lowby_mix.csv",),
        force,
    )
    srtm = terrain_compare(out, aoi)
    windows = window_table(root, out, aoi, drape)
    return readme_stage(out, dem, drape, mix, srtm, windows)


def main(argv: list[str] | None = None) -> int:
    """Run the M1.8 input stages from the repository root; return the exit code."""
    ap = argparse.ArgumentParser(prog="python -m highland.viewer_run", description=__doc__)
    ap.add_argument("--root", default=".", help="repository root")
    ap.add_argument("--force", action="store_true", help="recompute every stage")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    log.setLevel(logging.INFO)
    run(Path(args.root), args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
