# ruff: noqa: E501
"""Scripted M1.8 inputs for the web viewer (outputs/M1.8/). Needs the network.

`python -m highland.viewer_run [--force]` writes the buffered GLO-30 DEM (ADR 0030) and composites
the candidate Sentinel-2 drape windows, then picks one by the amended D2 rule (ADR 0031).
`highland.viewer.build()` reads these files and never touches the network.
"""

from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from highland import composites as C
from highland import stac
from highland import terrain as T
from highland.inventory import _window_span, aoi_hash
from highland.patches_run import export_environment, stage

log = logging.getLogger(__name__)

SCHEMA = 1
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
        C.composite_window(items, aoi, season, sy, out / "s2", geobox=fine)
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

Environment: `environment.explicit.txt` ({env}). rasterio {rio}, GDAL {gdal}, PROJ {proj},
odc-stac {odc}, odc-geo {geo}.
"""


def readme_stage(out: Path, dem: dict[str, Any], drape: dict[str, Any]) -> dict[str, Any]:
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
            env=env,
            rio=versions["rasterio"],
            gdal=versions["gdal"],
            proj=versions["proj"],
            odc=versions["odc-stac"],
            geo=versions["odc-geo"],
        )
    )
    summary = {"schema": SCHEMA, "dem": dem, "drape": drape, "versions": versions}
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
    return readme_stage(out, dem, drape)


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
