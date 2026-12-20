"""Offline tests for the helper functions of highland.landsat_run (synthetic data)."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pystac
import pytest
import rasterio
from affine import Affine
from odc.geo.geobox import GeoBox

from highland import composites as C
from highland import landsat_run as R

GB = GeoBox((3, 4), Affine(30, 0, 500010.0, 0, -30, 700020.0), "EPSG:32644")


def _it(platform: str, dt: datetime, tier: str = "T1") -> pystac.Item:
    return pystac.Item(
        id=f"{platform}_{dt:%Y%m%d}",
        geometry=None,
        bbox=None,
        datetime=dt,
        properties={"platform": platform, "landsat:collection_category": tier},
    )


def test_count_tables_by_year_platform_and_set() -> None:
    a = _it("landsat-8", datetime(2023, 1, 5, tzinfo=UTC))
    b = _it("landsat-8", datetime(2023, 2, 5, tzinfo=UTC), "T2")
    c = _it("landsat-9", datetime(2023, 3, 5, tzinfo=UTC))
    t = R.count_tables([a, b, c], [a, c])
    got = {(r.set, r.year, r.platform): r.n for r in t.itertuples()}
    assert got[("all", 2023, "landsat-8")] == 2 and got[("t1", 2023, "landsat-8")] == 1
    assert got[("all", 2023, "landsat-9")] == 1


def _archive(path, platforms, vals, seasons=None):
    nt = len(platforms)
    nb = np.stack([np.full((3, 4), v, np.float32) for v in vals])
    np.savez_compressed(
        path,
        packed=np.packbits(np.ones((nt, 3, 4), bool), axis=-1),
        shape=np.array((nt, 3, 4)),
        acq_ids=np.array([f"a{i}" for i in range(nt)]),
        platform=np.array(platforms),
        season=np.array(seasons or ["SWM"] * nt),
        date_local=np.array(["2005-06-01"] * nt),
        year_day=np.arange(nt, dtype=np.int32) + 100,
        slc_off=np.zeros(nt, bool),
        sun_azimuth_deg=np.full(nt, 90.0, np.float32),
        sun_elevation_deg=np.full(nt, 55.0, np.float32),
        **{f"idx_none_{n}": nb for n in C.LS_INDEX_NAMES},
    )


def test_overlap_diagnostic_and_unpack(tmp_path) -> None:
    p = tmp_path / "ls_2013.npz"
    _archive(p, ["landsat-7", "landsat-8", "landsat-8"], [0.2, 0.5, 0.7])
    arch = C.unpack_landsat_archive(p, ["none"])
    assert arch["valid"].shape == (3, 3, 4) and set(arch["indices"]["none"]) == set(
        C.LS_INDEX_NAMES
    )
    ov = R.overlap_diagnostic({2013: p}, ["none"], np.ones((3, 4), bool))
    row = ov[(ov["index"] == "nbr")].iloc[0]
    assert (row["older"], row["newer"], row["n_pixels"]) == ("landsat-7", "landsat-8", 12)
    assert row["median"] == pytest.approx(0.4)  # median(0.5, 0.7) = 0.6 minus 0.2
    assert len(ov) == 3  # one pair, three indices, one method


def test_write_stacks_one_band_per_year(tmp_path) -> None:
    from highland.io import write_cog

    names = ("nbr", "ndmi", "ndvi")
    for k, sy in enumerate((2001, 2002)):
        write_cog(
            np.full((3, 3, 4), 0.1 * (k + 1), np.float32), tmp_path / f"ls_{sy}_indices_none.tif",
            GB.transform, "EPSG:32644", np.nan, names,
        )  # fmt: skip
    out = R.write_stacks(tmp_path, [2001, 2002], ["none"], GB)
    assert out == ["nbr_none_stack.tif", "ndmi_none_stack.tif", "ndvi_none_stack.tif"]
    with rasterio.open(tmp_path / "ndmi_none_stack.tif") as ds:
        assert ds.count == 2 and list(ds.descriptions) == ["sy2001", "sy2002"]
        assert ds.read(2)[0, 0] == pytest.approx(0.2)


def test_write_readme(tmp_path) -> None:
    res = {
        "roy_table": None,
        "items": {
            "search": ["1999-12-01", "2026-11-30"],
            "n_items": 5,
            "n_t1": 4,
            "items_sha256": "ab" * 32,
        },
        "years": [2000, 2026],
        "methods": ["none"],
        "finished_utc": "2026-12-20T00:00:00+00:00",
        "peak_rss_mb": 1.0,
    }
    p = R.write_readme(tmp_path, res)
    text = p.read_text()
    assert "python -m highland.landsat_run`" in text and "tier T1" in text
    res["roy_table"] = {"path": "x.csv"}
    assert "--roy-table x.csv" in R.write_readme(tmp_path, res).read_text()


def test_near_date_diagnostic_pairs_within_gap(tmp_path) -> None:
    pa, pb = tmp_path / "ls_2013.npz", tmp_path / "ls_2014.npz"
    _archive(pa, ["landsat-7", "landsat-7"], [0.2, 0.9])
    _archive(pb, ["landsat-8"], [0.5])
    # dates: _archive sets all to 2005-06-01; move them to make gaps of 3 and 30 days.
    for p, dates in ((pa, ["2013-12-01", "2013-10-01"]), (pb, ["2013-12-04"])):
        z = dict(np.load(p))
        z["date_local"] = np.array(dates)
        np.savez_compressed(p, **z)
    nd, pooled, wt = R.near_date_diagnostic({2013: pa, 2014: pb}, ["none"], np.ones((3, 4), bool))
    row = nd[nd["index"] == "nbr"]
    assert len(row) == 1 and row.iloc[0]["gap_days"] == 3 and row.iloc[0]["n_pixels"] == 12
    assert row.iloc[0]["median"] == pytest.approx(0.3)  # 0.5 - 0.2, not the 30-day-apart 0.9 scene
    p = pooled[(pooled["index"] == "nbr") & (pooled["newer"] == "landsat-8")].iloc[0]
    assert p["n_pairs"] == 1 and p["n_pixels"] == 12
    w = wt[(wt["index"] == "nbr") & (wt["newer"] == "landsat-8")].iloc[0]
    assert w["unique_pixels"] == 12 and w["multi_counted_pixels"] == 0
