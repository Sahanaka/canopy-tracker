"""Scripted M1.5 run: Landsat annual composites 2000-now on the 30 m grid (outputs/M1.5/).

`python -m highland.landsat_run [--roy-table CSV]` (CSV: data/harmonisation/roy2016_table2.csv)
searches Planetary Computer (cached), builds one
season-year composite per year (December of the previous year to November) of NBR, NDMI, NDVI with
counts, thin flag, season and sensor mix and the ADR 0022 terrain layers, the pre-SLC-failure
baseline, the per-year stacks and the harmonisation overlap diagnostic. Resumable. All numbers the
ADRs quote come from `run_summary.json` and the CSV tables written here.
"""

from __future__ import annotations

import argparse
import json
import logging
import resource
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from highland import composites as C
from highland import landsat as LS
from highland import stac
from highland import terrain as T

log = logging.getLogger(__name__)

SEARCH = ("1999-12-01", "2026-11-30")  # season-years 2000-2026 (ADR 0011: first Landsat year 2000)
ADR17_SHAPE = (335, 334)  # Landsat 30 m grid, ADR 0017
ADR17_CORNER = (489165.0, 758085.0)
DEM_MARGIN_CELLS = 1  # one extra buffer cell beyond ceil(W / res); the guard still checks it
OVERLAP_PAIRS = (  # (older sensor, newer sensor): who is compared in overlap years
    ("landsat-5", "landsat-7"),
    ("landsat-7", "landsat-8"),
    ("landsat-8", "landsat-9"),
)
NEAR_DATE_MAX_DAYS = (
    8  # days; set by the science review. L7 and L8 orbits are offset by 8 days, so <= 8 finds the
)
# nearest possible pairs (an L8 scene 8 days before or after an L7 scene)
ADR11_CALENDAR_COUNTS = "docs/decisions/0011-composite-windows-and-landsat-start.md"


def _rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def _timed(timings: dict[str, Any], key: str, t0: float) -> None:
    timings[key] = {"seconds": round(time.time() - t0, 2), "maxrss_mb": round(_rss_mb(), 1)}


def search_cached(aoi: Any, cache: Path, refresh: bool = False) -> list[Any]:
    """Return the Landsat items for SEARCH, reading `cache` when present (JSON ItemCollection)."""
    if cache.exists() and not refresh:
        return stac.load_items(cache)
    items = stac.search_items(stac.LANDSAT_COLLECTION, aoi, *SEARCH)
    stac.save_items(items, cache)
    return items


def count_tables(items: list[Any], kept: list[Any]) -> pd.DataFrame:
    """Return acquisitions per calendar year and platform, all items and T1 kept, as one table."""
    rows = []
    for label, its in (("all", items), ("t1", kept)):
        t = stac.item_table(its)
        t["year"] = pd.to_datetime(t["datetime"]).dt.year
        for (y, p), n in t.groupby(["year", "platform"]).size().items():
            rows.append({"set": label, "year": int(y), "platform": p, "n": int(n)})
    return pd.DataFrame(rows)


def dem_context(aoi: Any, geobox: Any, elev_min: float) -> dict[str, Any]:
    """Load the Copernicus DEM on the Landsat grid plus a horizon buffer; return the context dict.

    The buffer (m) is horizon_buffer_m(z_min of the grid, elev_min, 2527 m) rounded up to whole
    30 m cells plus DEM_MARGIN_CELLS; it is widened and reloaded if the buffered DEM's own z_min
    needs more. Keys: dem_buf (m, float32), buf_cells, z_min, buffer_m_needed, elev_min.
    """
    base = T.load_cop_dem(aoi, T.nested_geobox(geobox, 1, 0.0))
    z_min = float(np.nanmin(base.values))
    need = T.horizon_buffer_m(z_min, elev_min)
    cells = T.buffer_cells(need) + DEM_MARGIN_CELLS
    while True:
        dem = T.load_cop_dem(aoi, T.nested_geobox(geobox, 1, cells * 30.0))
        b = cells
        inner = dem.values[b:-b, b:-b]
        need2 = T.horizon_buffer_m(float(np.nanmin(inner)), elev_min)
        if need2 <= cells * 30.0:
            return {
                "dem_buf": dem.values.astype(np.float32),
                "buf_cells": cells,
                "z_min": float(np.nanmin(inner)),
                "buffer_m_needed": need2,
                "elev_min": elev_min,
                "dem_items": dem.attrs.get("items", ""),
            }
        cells = T.buffer_cells(need2) + DEM_MARGIN_CELLS


def sun_table(items: list[Any], lon: float, lat: float) -> pd.DataFrame:
    """Return the per-acquisition sun-angle check (STAC vs NOAA at the AOI centre), degrees."""
    rows = []
    for key, grp in stac.acquisition_groups(items, "landsat").items():
        s = C.choose_sun_angles(grp, lon, lat)
        rows.append({"acq_id": key, **s})
    return pd.DataFrame(rows)


def overlap_diagnostic(archives: dict[int, Path], methods: list[str], inside: Any) -> pd.DataFrame:
    """Return paired sensor differences (newer - older, unitless) per season-year, pair, index.

    From the per-scene archives: per-pixel medians of each sensor, pixels with at least one
    observation from both (D3 of the plan). Covers every pair that has scenes in a year.
    """
    rows = []
    for sy, path in sorted(archives.items()):
        a = C.unpack_landsat_archive(path, methods)
        plats = a["platform"]
        for older, newer in OVERLAP_PAIRS:
            if older not in plats or newer not in plats:
                continue
            for m in methods:
                for name in C.LS_INDEX_NAMES:
                    r = C.paired_sensor_difference(
                        a["indices"][m][name], a["valid"], plats, older, newer, inside
                    )
                    rows.append(
                        {"season_year": sy, "older": older, "newer": newer, "method": m,
                         "index": name, **r}
                    )  # fmt: skip
    return pd.DataFrame(rows)


def near_date_diagnostic(
    archives: dict[int, Path], methods: list[str], inside: Any, max_days: int = NEAR_DATE_MAX_DAYS
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Return (pairs, pooled, weighting) tables of same-pixel differences (newer - older).

    Every older/newer scene pair of OVERLAP_PAIRS whose local dates are at most `max_days` apart
    (any season-year, so pairs across 1 December are found) is compared at the pixels valid in
    both. `pairs` has one row per pair, index and method (n pixels, median, p25, p75, date gap);
    `pooled` pools the pixel differences of all pairs of a platform pair (n, median, p25, p75);
    `weighting` shows how pooled, per-pair median and per-pair mean summaries differ and how many
    pixels are counted in several pairs (composites.weighting_summary).
    """
    from datetime import date
    from functools import lru_cache

    meta = []
    for sy, p in sorted(archives.items()):
        z = np.load(p)
        for i, (pl, d) in enumerate(zip(z["platform"], z["date_local"], strict=True)):
            meta.append((sy, i, str(pl), str(d)))

    @lru_cache(maxsize=4)
    def arch(sy: int) -> dict:
        return C.unpack_landsat_archive(archives[sy], methods)

    rows, pool, wt = [], {}, {}
    for older, newer in OVERLAP_PAIRS:
        pairs = [
            (a, b)
            for a in meta
            if a[2] == older
            for b in meta
            if b[2] == newer
            and abs((date.fromisoformat(b[3]) - date.fromisoformat(a[3])).days) <= max_days
        ]
        pairs.sort(key=lambda ab: (ab[0][0], ab[0][3]))
        for a, b in pairs:
            gap = (date.fromisoformat(b[3]) - date.fromisoformat(a[3])).days
            xa, xb = arch(a[0]), arch(b[0])
            for m in methods:
                for name in C.LS_INDEX_NAMES:
                    d = C.near_date_difference(
                        xa["indices"][m][name][a[1]], xa["valid"][a[1]],
                        xb["indices"][m][name][b[1]], xb["valid"][b[1]], inside,
                    )  # fmt: skip
                    pool.setdefault((older, newer, m, name), []).append(d)
                    ids = np.flatnonzero((xa["valid"][a[1]] & xb["valid"][b[1]] & inside).ravel())
                    w = wt.setdefault((older, newer, m, name), ([], [], []))
                    w[0].append(d)
                    w[1].append(ids)
                    w[2].append(f"{a[2]}_{a[3]}")
                    rows.append(
                        {"older": older, "newer": newer, "method": m, "index": name,
                         "date_older": a[3], "date_newer": b[3], "gap_days": gap,
                         **C.summarise_differences(d)}
                    )  # fmt: skip
    pooled = [
        {"older": k[0], "newer": k[1], "method": k[2], "index": k[3],
         "n_pairs": len(v), **C.summarise_differences(np.concatenate(v))}
        for k, v in pool.items()
    ]  # fmt: skip
    weighting = [
        {"older": k[0], "newer": k[1], "method": k[2], "index": k[3], **C.weighting_summary(*v)}
        for k, v in wt.items()
    ]
    return pd.DataFrame(rows), pd.DataFrame(pooled), pd.DataFrame(weighting)


def write_stacks(out: Path, years: list[int], methods: list[str], geobox: Any) -> list[str]:
    """Write nbr/ndmi/ndvi_<method>_stack.tif (one band per season-year) for M1.6; return names."""
    import rasterio

    from highland.io import write_cog

    written = []
    for m in methods:
        for name in C.LS_INDEX_NAMES:
            bands = []
            for sy in years:
                with rasterio.open(out / f"ls_{sy}_indices_{m}.tif") as ds:
                    bands.append(ds.read(ds.descriptions.index(name) + 1))
            p = out / f"{name}_{m}_stack.tif"
            write_cog(
                np.stack(bands).astype(np.float32), p, geobox.transform, str(geobox.crs), np.nan,
                [f"sy{sy}" for sy in years], {"index": name, "harmonisation": m},
            )  # fmt: skip
            written.append(p.name)
    return written


def _versions() -> str:
    """Return a one-line summary of the geospatial library versions in use."""
    import importlib.metadata as md

    import pyproj
    import rasterio

    vers = {n: md.version(n) for n in ("rasterio", "odc-stac", "odc-loader", "odc-geo", "numpy")}
    vers["GDAL"] = rasterio.__gdal_version__
    vers["PROJ"] = pyproj.proj_version_str
    return ", ".join(f"{k} {v}" for k, v in vers.items())


def write_readme(out: Path, res: dict[str, Any]) -> Path:
    """Write outputs/M1.5/README.md: how the files were produced (commands, inputs, layout)."""
    roy = res.get("roy_table")
    flag = f" --roy-table {roy['path']}" if roy else ""
    cold = (
        "\n`run_summary_cold.json` is the summary of the first (cold) invocation; later resumed\n"
        "invocations overwrite `run_summary.json`, keeping per-year timings from `meta/*.json`.\n"
        if (out / "run_summary_cold.json").exists()
        else ""
    )
    text = f"""# outputs/M1.5 - Landsat annual composites (30 m, EPSG:32644)

Produced by `python -m highland.landsat_run{flag}` from the
repository root (docs/plans/M1.5.md; ADRs 0019-0022). Generated files, git-ignored. Re-running
resumes: a season-year is skipped when its items, harmonisation variants, grid, AOI and DEM match.

- Search: Planetary Computer `landsat-c2-l2`, {res["items"]["search"][0]} to
  {res["items"]["search"][1]}, {res["items"]["n_items"]} items,
  {res["items"]["n_t1"]} in tier T1 used (`items_sha256`
  {res["items"]["items_sha256"][:16]}...). Cached in `cache/items_landsat.json`.
- Year = season-year Dec(y-1)-Nov(y), local (Asia/Colombo) dates; {res["years"][0]} to
  {res["years"][1]}.
- Scaling DN x 0.0000275 - 0.2 once; QA_PIXEL clear (bits 0, 1, 3, 4, 5; bit 2 on L8/9) and
  QA_RADSAT ok.
- `near_date_pairs.csv`: same-pixel differences (newer minus older sensor) between scenes at most
  {NEAR_DATE_MAX_DAYS} days apart, both valid, from the per-scene archives, per pair, index and
  variant (n pixels, median, IQR). `near_date_pooled.csv` pools the pixels of each sensor pair;
  `near_date_weighting.csv` compares pooled, per-pair-median and per-pair-mean summaries and counts
  pixels used in several pairs. None of them chooses a weighting (ADR 0020).
- Harmonisation variants on disk: {", ".join(res["methods"])}.
- Versions: {_versions()}; the resolved environment is `environment.explicit.txt`.
- Run finished {res["finished_utc"]}; peak RSS {res["peak_rss_mb"]} MB; numbers in
  `run_summary.json`.

Files: `ls_<sy>_indices_<method>.tif` (nbr, ndmi, ndvi, *_swm), `ls_<sy>_obs.tif` (uint16, 65535 =
outside AOI), `ls_<sy>_shadow.tif` (ADR 0022), `<index>_<method>_stack.tif` (band per season-year),
`baseline_preslcoff_<method>*.tif`, `scenes/ls_<sy>.npz` (bit-packed valid masks + per-scene
indices + sun angles), `scenes_used.csv`, `composite_summary.csv`, `overlap_diagnostic.csv`,
`near_date_pairs.csv`, `near_date_pooled.csv`, `near_date_weighting.csv`,
`sun_angle_check.csv`, `item_counts.csv`, `meta/*.json`, `run_summary.json`.
{cold}"""
    p = out / "README.md"
    p.write_text(text)
    return p


def run_all(
    root: str | Path,
    out_dir: str | Path | None = None,
    roy_table: str | Path | None = None,
    years: list[int] | None = None,
    workers: int = 4,
    force: bool = False,
) -> dict[str, Any]:
    """Run M1.5 end to end into out_dir (default <root>/outputs/M1.5); return the run summary."""
    from highland.aoi import load_aoi
    from highland.inventory import aoi_inside_mask

    root = Path(root)
    out = Path(out_dir) if out_dir else root / "outputs" / "M1.5"
    out.mkdir(parents=True, exist_ok=True)
    timings: dict[str, Any] = {}
    res: dict[str, Any] = {"started_utc": pd.Timestamp.now("UTC").isoformat()}

    # ---- items ---------------------------------------------------------------------------------
    t0 = time.time()
    aoi = load_aoi()
    items = search_cached(aoi, out / "cache" / "items_landsat.json")
    kept, dropped = stac.filter_tier(items)
    counts = count_tables(items, kept)
    counts.to_csv(out / "item_counts.csv", index=False)
    res["items"] = {
        "search": list(SEARCH),
        "n_items": len(items),
        "n_t1": len(kept),
        "n_dropped_not_t1": len(dropped),
        "dropped_by_platform": pd.Series([i.properties["platform"] for i in dropped])
        .value_counts()
        .to_dict(),
        "dropped_ids": sorted(i.id for i in dropped),
        "items_sha256": C.items_hash(kept),
    }
    geobox = stac.aoi_geobox(aoi, kept, "landsat")
    assert tuple(geobox.shape) == ADR17_SHAPE, geobox.shape
    assert (geobox.transform.c, geobox.transform.f) == ADR17_CORNER, geobox.transform
    inside = aoi_inside_mask(aoi, geobox)
    res["grid"] = {
        "shape": list(geobox.shape),
        "corner": list(ADR17_CORNER),
        "crs": str(geobox.crs),
        "aoi_cells": int(inside.sum()),
    }
    sy_all = sorted({C.season_year_of(stac.local_date(i.datetime)) for i in kept})  # type: ignore[arg-type]
    years = years or sy_all
    res["years"] = [years[0], years[-1]]
    _timed(timings, "items_grid", t0)

    # ---- sun angles, DEM buffer ----------------------------------------------------------------
    t0 = time.time()
    c = aoi.to_crs("EPSG:4326").geometry.iloc[0].centroid
    sun = sun_table(kept, c.x, c.y)
    sun.to_csv(out / "sun_angle_check.csv", index=False)
    elev_min = float(sun["elev"].min())
    res["sun"] = {
        "n_acquisitions": len(sun),
        "elev_min_used_deg": elev_min,
        "stac_elev_min_deg": float(sun["stac_elev"].min()),
        "slope_equiv_max_deg": float(sun["slope_equiv_deg"].max()),
        "slope_equiv_median_deg": float(sun["slope_equiv_deg"].median()),
        "d_az_range_deg": [float(sun["d_az"].min()), float(sun["d_az"].max())],
        "d_elev_range_deg": [float(sun["d_elev"].min()), float(sun["d_elev"].max())],
        "n_aoi_centre_fallback": int((sun["source"] == "aoi_centre").sum()),
        "tolerance_deg": 1.01,
    }
    dem = dem_context(aoi, geobox, elev_min)
    res["dem"] = {k: v for k, v in dem.items() if k != "dem_buf"}
    res["dem"]["buffer_m_loaded"] = dem["buf_cells"] * 30.0
    _timed(timings, "sun_dem", t0)

    # ---- harmonisation variants ----------------------------------------------------------------
    methods = ["none"]
    table = None
    if roy_table:
        table = LS.load_roy_table(roy_table)
        methods.append("roy2016_ols")
        res["roy_table"] = {
            "path": str(roy_table),
            "coefficients": {k: list(v) for k, v in table.items()},
        }
    else:
        res["roy_table"] = None
    res["methods"] = methods

    # ---- annual composites ---------------------------------------------------------------------
    t0 = time.time()
    per_year: dict[str, Any] = {}
    for sy in years:
        ty = time.time()
        C.annual_landsat(kept, aoi, sy, out, geobox, dem, methods, table, workers, force)
        per_year[str(sy)] = {
            "seconds": round(time.time() - ty, 1),
            "maxrss_mb": round(_rss_mb(), 1),
        }
        log.info("season-year %d done in %.1f s", sy, time.time() - ty)
    for sy in years:  # a resumed run keeps the timing recorded when the year was computed
        rec = json.loads((out / "meta" / f"ls_{sy}.json").read_text()).get("timing")
        if rec:
            per_year[str(sy)] = rec
    timings["years"] = per_year
    _timed(timings, "annual", t0)
    timings["annual"]["seconds_this_invocation"] = timings["annual"]["seconds"]
    timings["annual"]["seconds"] = round(sum(v["seconds"] for v in per_year.values()), 1)
    timings["annual"]["maxrss_mb"] = max(v["maxrss_mb"] for v in per_year.values())

    # ---- collect -------------------------------------------------------------------------------
    t0 = time.time()
    summ, scenes = [], []
    for sy in years:
        meta = json.loads((out / "meta" / f"ls_{sy}.json").read_text())
        summ.append(meta["summary"])
        scenes.extend(meta["scenes"])
    pd.DataFrame(summ).to_csv(out / "composite_summary.csv", index=False)
    sc = pd.DataFrame(scenes)
    sc.to_csv(out / "scenes_used.csv", index=False)
    res["scenes"] = {
        "n": len(sc),
        "by_platform": sc["platform"].value_counts().to_dict(),
        "n_slc_off": int(sc["slc_off"].sum()),
        "n_zero_clear": int((sc["clear_fraction"] == 0).sum()),
        "sun_source_counts": sc["sun_source"].value_counts().to_dict(),
        "radsat_bad_share_max": float(sc["radsat_bad_share"].max()),
        "radsat_bad_share_mean": float(sc["radsat_bad_share"].mean()),
        "negative_share_mean": {b: float(sc[f"negative_{b}"].mean()) for b in LS.LS_BANDS},
        "below_valid_share_mean": {b: float(sc[f"below_valid_{b}"].mean()) for b in LS.LS_BANDS},
        "above_valid_share_mean": {b: float(sc[f"above_valid_{b}"].mean()) for b in LS.LS_BANDS},
        "below_valid_share_max": {b: float(sc[f"below_valid_{b}"].max()) for b in LS.LS_BANDS},
        "above_valid_share_max": {b: float(sc[f"above_valid_{b}"].max()) for b in LS.LS_BANDS},
    }
    ei = sc[
        [
            "edge_nbr_n_edge",
            "edge_nbr_n_interior",
            "edge_nbr_median_edge",
            "edge_nbr_median_interior",
        ]
    ]
    ok = ei.dropna()
    ok = ok[(ok["edge_nbr_n_edge"] >= 30) & (ok["edge_nbr_n_interior"] >= 30)]
    d = ok["edge_nbr_median_edge"] - ok["edge_nbr_median_interior"]
    res["edge_vs_interior_nbr"] = {
        "n_scenes_used": int(len(ok)),
        "min_pixels_per_group": 30,
        "median_difference": float(d.median()) if len(d) else None,
        "p25_p75": [float(d.quantile(0.25)), float(d.quantile(0.75))] if len(d) else None,
        "share_scenes_edge_lower": float((d < 0).mean()) if len(d) else None,
    }
    stacks = write_stacks(out, years, methods, geobox)
    archives = {sy: out / "scenes" / f"ls_{sy}.npz" for sy in years}
    ov = overlap_diagnostic(archives, methods, inside)
    ov.to_csv(out / "overlap_diagnostic.csv", index=False)
    nd, nd_pool, nd_wt = near_date_diagnostic(archives, methods, inside)
    nd_wt.to_csv(out / "near_date_weighting.csv", index=False)
    res["near_date_weighting"] = nd_wt.to_dict("records")
    nd.to_csv(out / "near_date_pairs.csv", index=False)
    nd_pool.to_csv(out / "near_date_pooled.csv", index=False)
    res["near_date_pooled"] = nd_pool.to_dict("records")
    res["near_date_max_days"] = NEAR_DATE_MAX_DAYS
    res["stacks"] = stacks
    _timed(timings, "collect", t0)

    # ---- baseline (D7a) ------------------------------------------------------------------------
    t0 = time.time()
    res["baseline"] = {}
    early = [archives[sy] for sy in years if sy <= 2003]
    if early:
        for m in methods:
            res["baseline"][m] = C.baseline_composite(early, out, geobox, inside, dem, m)
    _timed(timings, "baseline", t0)

    # ---- disk ----------------------------------------------------------------------------------
    sizes = {
        "total_bytes": sum(f.stat().st_size for f in out.rglob("*") if f.is_file()),
        "archive_bytes": sum(f.stat().st_size for f in (out / "scenes").glob("*.npz")),
        "cog_bytes": sum(f.stat().st_size for f in out.glob("*.tif")),
    }
    res["disk"] = sizes
    res["timings"] = timings
    res["peak_rss_mb"] = round(_rss_mb(), 1)
    res["finished_utc"] = pd.Timestamp.now("UTC").isoformat()
    (out / "run_summary.json").write_text(json.dumps(res, indent=1, default=float))
    write_readme(out, res)
    return res


def main(argv: list[str] | None = None) -> int:
    """Command line entry: python -m highland.landsat_run (see --help)."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", default=".", help="repository root (default: cwd)")
    p.add_argument(
        "--roy-table",
        default=None,
        help=f"Roy 2016 CSV with provenance comments, e.g. {LS.ROY_TABLE_PATH} (not shipped)",
    )
    p.add_argument("--years", nargs=2, type=int, default=None, metavar=("FIRST", "LAST"))
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--force", action="store_true")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    yrs = list(range(a.years[0], a.years[1] + 1)) if a.years else None
    res = run_all(a.root, roy_table=a.roy_table, years=yrs, workers=a.workers, force=a.force)
    print(json.dumps(res["timings"]["annual"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
