import hashlib
import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from affine import Affine
from shapely.geometry import box

from highland import patches as P
from highland import viewer as V
from highland.io import write_cog, write_geojson

CRS = "EPSG:32644"
X0, Y0 = 490000.0, 752000.0


def _tree(root, min_cells=13, ids=V.WEAK_PATCH_IDS):
    """Write a tiny outputs/ tree: 3 patches of 16 cells and one component of 2 cells."""
    year = np.zeros((40, 40), np.uint16)
    for r, c, y in ((2, 2, 2019), (10, 10, 2026), (20, 20, 2005)):
        year[r : r + 4, c : c + 4] = y
    year[30, 30:32] = 2024
    tr30 = Affine(30, 0, X0, 0, -30, Y0)
    write_cog(year, root / "M1.6" / "disturbance_year.tif", tr30, CRS, 0, descriptions=["year"])

    pid = P.anchor_pid(P.label_patches(year, 8, "year"))
    u, n = np.unique(pid[pid > 0], return_counts=True)
    table = pd.DataFrame({"pid": u, "n_cells": n, "year": year.ravel()[u - 1]})
    table["kept"] = table.n_cells >= 13
    m17 = root / "M1.7"
    m17.mkdir(parents=True)
    table.to_csv(m17 / "patches.csv", index=False)
    kept = P.vectorise(np.where(np.isin(pid, u[n >= 13]), pid, 0).astype(np.uint32), tr30, CRS)
    kept = kept.merge(table, on="pid")
    kept["patch_id"] = list(ids)
    kept["year_from"], kept["year_to"] = kept.year - 1, kept.year
    kept["low_by"] = ["2005-03-01", "2019-05-11", "2026-05-30"]
    for k in V.INDEX_FIELDS:
        if k not in kept:
            kept[k] = 0.5
    kept["slope_mean"] = [1.0, np.nan, 3.0]
    write_geojson(kept, m17 / "patches.geojson")
    (m17 / "run_summary.json").write_text(
        json.dumps({"patches": {"min_cells": min_cells}, "inputs": {"first_drop_year": 2005}})
    )

    m18 = root / "M1.8"
    dem = np.add.outer(np.linspace(800, 900, 40), np.linspace(0, 50, 40)).astype(np.float32)
    write_cog(dem, m18 / "dem_glo30_buffered.tif", tr30, CRS, np.nan, descriptions=["elevation_m"])
    tr10 = Affine(10, 0, X0, 0, -10, Y0)
    rgb = np.random.default_rng(0).uniform(0, 0.2, (3, 120, 120)).astype(np.float32)
    n_obs = np.full((120, 120), 5, np.uint16)
    n_obs[:10] = 0
    rgb[:, :10] = np.nan
    stem = m18 / "s2" / "s2_2026_SWM"
    write_cog(
        rgb, f"{stem}_reflectance.tif", tr10, CRS, np.nan, descriptions=["red", "green", "blue"]
    )
    write_cog(n_obs, f"{stem}_obs.tif", tr10, CRS, 65535, descriptions=["n_obs"])
    chosen = {
        "season": "SWM",
        "season_year": 2026,
        "first_date": "2026-05-01",
        "last_date": "2026-09-28",
        "n_acquisitions": 38,
        "share_le2_obs": 0.001,
        "share_zero_obs": 0.0,
    }
    (m18 / "run_summary.json").write_text(json.dumps({"drape": {"chosen": chosen}}))
    return root


def _aoi():
    return gpd.GeoDataFrame(geometry=[box(X0, Y0 - 1200, X0 + 1200, Y0)], crs=CRS).to_crs(4326)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = _tree(tmp_path_factory.mktemp("outputs"))
    dest = tmp_path_factory.mktemp("viewer") / "data"
    return root, dest, V.build(root, dest, aoi=_aoi())


def test_build_writes_every_file_and_a_consistent_manifest(built):
    _, dest, m = built
    assert sorted(p.name for p in dest.iterdir()) == sorted(V.BUILD_FILES)
    assert m == json.loads((dest / "manifest.json").read_text())
    for f in m["files"].values():
        data = (dest / f["file"]).read_bytes()
        assert (len(data), hashlib.sha256(data).hexdigest()) == (f["bytes"], f["sha256"])
    assert set(m["legends"]) == {"s2", "hillshade", "patches", "below_floor", "aoi"}
    assert m["default_exaggeration"] == 1
    assert m["years"]["counts"]["2019"] == 1 and sum(m["years"]["counts"].values()) == 3
    assert len(m["years"]["colours"]) == 22
    assert "1 components" in m["legends"]["below_floor"]["title"]
    index = json.loads((dest / "patches_index.json").read_text())["patches"]
    assert [p["year"] for p in index] == [2005, 2019, 2026]
    assert all(p["weak"] for p in index)
    assert None in [p["slope_mean"] for p in index]  # NaN is written as null
    assert "timestamp" not in json.dumps(m)
    assert m["title"] == V.TITLE
    assert m["files_bytes"] == sum((dest / f["file"]).stat().st_size for f in m["files"].values())
    size = json.loads((built[0] / "M1.8" / "run_summary.json").read_text())["viewer_size"]
    assert size["data_bytes"] == sum(p.stat().st_size for p in dest.iterdir())
    assert "except 1 openings" in m["legends"]["s2"]["notes"][0]
    assert any(
        n.startswith("1 patches labelled 2005 to 2015") for n in m["legends"]["hillshade"]["notes"]
    )
    west, south, east, north = m["max_bounds"]
    assert west < m["bounds"][0] and north > m["bounds"][3]
    assert east > m["bounds"][2] and south < m["bounds"][1]


def test_two_builds_are_byte_identical(built, tmp_path):
    root, dest, _ = built
    V.build(root, tmp_path / "data", aoi=_aoi())
    for name in V.BUILD_FILES:
        assert (tmp_path / "data" / name).read_bytes() == (dest / name).read_bytes(), name


def test_build_rejects_another_floor_and_a_missing_weak_id(tmp_path):
    with pytest.raises(RuntimeError, match="min_cells"):
        V.build(_tree(tmp_path / "a", min_cells=6), tmp_path / "da", aoi=_aoi())
    ids = ("2019-r009c110", "2026-r256c262", "other")
    with pytest.raises(RuntimeError, match="weakly supported"):
        V.build(_tree(tmp_path / "b", ids=ids), tmp_path / "db", aoi=_aoi())


def test_build_rejects_patches_csv_that_disagrees_with_the_year_grid(tmp_path):
    root = _tree(tmp_path / "o")
    csv = root / "M1.7" / "patches.csv"
    t = pd.read_csv(csv)
    t.loc[~t.kept, "n_cells"] += 1
    t.to_csv(csv, index=False)
    with pytest.raises(RuntimeError, match="patches.csv"):
        V.build(root, tmp_path / "d", aoi=_aoi())


def test_build_names_missing_inputs(tmp_path):
    with pytest.raises(FileNotFoundError, match="M1.8"):
        root = _tree(tmp_path / "o")
        (root / "M1.8" / "dem_glo30_buffered.tif").unlink()
        V.build(root, tmp_path / "d", aoi=_aoi())


def test_pad_edges_removes_the_wall():
    dem = np.full((20, 20), 1000.0, np.float32)
    tiles, _, zooms = V.terrain_tiles(dem, Affine(30, 0, X0, 0, -30, Y0), CRS)
    assert zooms == (10, 13)
    from io import BytesIO

    from PIL import Image

    from highland.tiles import decode_terrarium

    for data in tiles.values():
        h = decode_terrarium(np.asarray(Image.open(BytesIO(data)).convert("RGB")))
        assert np.abs(h - 1000).max() < 0.01


def test_stretch_and_alpha():
    rgb = np.full((3, 2, 2), 0.1, np.float32)
    rgb[:, 0, 0] = np.nan
    rgb[:, 1, 1] = 0.3
    lo, hi = V.stretch_limits(rgb, np.ones((2, 2), bool))
    assert lo == pytest.approx(0.1) and hi == pytest.approx(0.3)
    img = V.to_rgba(rgb, lo, hi)
    assert img[0, 0].tolist() == [0, 0, 0, 0]
    assert img[0, 1].tolist() == [0, 0, 0, 255] and img[1, 1].tolist() == [255, 255, 255, 255]


def test_check_size(tmp_path):
    (tmp_path / "f").write_bytes(b"x" * 2000)
    assert V.check_size(tmp_path) == 2000
    with pytest.raises(RuntimeError):
        V.check_size(tmp_path, limit_mb=0.001)


def test_serve_answers_range_requests(tmp_path):
    (tmp_path / "a.pmtiles").write_bytes(b"0123456789")
    srv = V.make_server(tmp_path, 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/a.pmtiles"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(rng=None):
        headers = {"Range": rng} if rng else {}
        with opener.open(urllib.request.Request(url, headers=headers), timeout=10) as r:
            return r.status, r.read(), r.headers.get("Content-Range")

    try:
        assert get("bytes=2-4") == (206, b"234", "bytes 2-4/10")
        assert get("bytes=7-") == (206, b"789", "bytes 7-9/10")
        assert get("bytes=-2") == (206, b"89", "bytes 8-9/10")
        assert get("bytes=8-99") == (206, b"89", "bytes 8-9/10")
        assert get()[:2] == (200, b"0123456789")
        with pytest.raises(urllib.error.HTTPError) as e:
            get("bytes=10-12")
        assert e.value.code == 416
    finally:
        srv.shutdown()
        srv.server_close()


def test_fetch_vendor_rejects_a_bad_cached_file(tmp_path):
    url = next(iter(V.VENDOR))
    V.vendor_path(tmp_path, url).write_bytes(b"tampered")
    with pytest.raises(RuntimeError, match="sha256"):
        V.fetch_vendor(tmp_path)


VIEWER = Path(__file__).resolve().parents[1] / "viewer"


def test_index_html_requests_only_the_pinned_cdn_files():
    html = (VIEWER / "index.html").read_text()
    urls = set(re.findall(r"https://[^\s\"']+", html))
    # the worker is requested by maplibre-gl.mjs itself
    assert urls == {u for u in V.VENDOR if not u.endswith("maplibre-gl-worker.mjs")}
    assert "https://" not in (VIEWER / "app.js").read_text()
    assert f"<title>{V.TITLE}</title>" in html and f'<h1 id="title">{V.TITLE}</h1>' in html


def test_image_date_note_without_openings_inside_the_window():
    drape = {"season": "SWM", "season_year": 2026, "first_date": "2026-05-01"}
    assert "May–Sep 2026, after every event;" in V.image_date_note(drape, ["2025-01-01"])


def test_committed_viewer_data_matches_its_manifest_and_size_limit():
    manifest = json.loads((VIEWER / "data" / "manifest.json").read_text())
    for f in manifest["files"].values():
        data = (VIEWER / "data" / f["file"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == f["sha256"], f["file"]
    urls = {f["url"]: f["sha256"] for lib in manifest["libraries"] for f in lib["files"]}
    assert urls == V.VENDOR
    assert manifest["footer"] in (VIEWER / "index.html").read_text()
    V.check_size(VIEWER)


def test_tile_checks_on_a_synthetic_build(built):
    import rasterio

    from highland import viewer_checks as K
    from highland.inventory import aoi_inside_mask

    root, dest, _ = built
    with rasterio.open(root / "M1.8" / "dem_glo30_buffered.tif") as src:
        dem, tr = src.read(1), src.transform
    table = K.terrain_check(dem, tr, CRS, dest / "terrain.pmtiles")
    assert table.zoom.tolist() == [10, 11, 12, 13]
    assert (table.max_abs_vs_build_renderer_m <= 1 / 512 + 1e-3).all()
    with rasterio.open(root / "M1.8" / "s2" / "s2_2026_SWM_reflectance.tif") as src:
        rgb, str_ = src.read(), src.transform
    with rasterio.open(root / "M1.8" / "s2" / "s2_2026_SWM_obs.tif") as src:
        n_obs = src.read(1)
    inside = aoi_inside_mask(_aoi(), V._geobox(n_obs.shape, str_, CRS))
    lo, hi = V.stretch_limits(rgb, inside & (n_obs >= V.STRETCH_MIN_OBS))
    vec = K.vector_check(root / "M1.7" / "patches.geojson", dest / "vectors.pmtiles")
    assert vec.n_patches[0] == 3 and vec.max_vertex_displacement_m[0] < 1.0
    s2 = K.drape_check(rgb, str_, CRS, lo, hi, dest / "s2_truecolour.pmtiles")
    assert (s2.max_abs_vs_fresh_render_dn == 0).all()
