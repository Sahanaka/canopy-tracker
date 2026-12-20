"""Unit tests for Landsat C2 scaling, QA_RADSAT and harmonisation (synthetic arrays)."""

import numpy as np
import pytest

from highland import landsat as L


def test_scaling_known_values_float32_no_wrap() -> None:
    dn = np.array([0, 1, 7273, 43636, 65535], np.uint16)
    out = L.sr_dn_to_reflectance(dn)
    assert out.dtype == np.float32
    assert np.isnan(out[0])  # fill
    assert out[1] == pytest.approx(1 * 2.75e-5 - 0.2, abs=1e-6)  # kept, negative, no wrap
    assert out[2] == pytest.approx(7273 * 2.75e-5 - 0.2, abs=1e-6)
    assert out[3] == pytest.approx(43636 * 2.75e-5 - 0.2, abs=1e-6)
    assert out[4] == pytest.approx(65535 * 2.75e-5 - 0.2, abs=1e-5)
    assert out[1] < 0 < out[2]  # 7273 is about 0 reflectance by construction (0.0000075)


def test_scaling_rejects_float_input() -> None:
    with pytest.raises(TypeError):
        L.sr_dn_to_reflectance(np.array([0.1, 0.2], np.float32))


def test_range_shares() -> None:
    dn = np.array([0, 0, 100, 7273, 20000, 43636, 50000, 50001], np.uint16)
    s = L.sr_range_shares(dn)
    assert s["fill_share"] == pytest.approx(2 / 8)
    assert s["below_valid_share"] == pytest.approx(1 / 6)
    assert s["above_valid_share"] == pytest.approx(2 / 6)
    inside = np.array([0, 0, 1, 1, 1, 1, 0, 0], bool)
    assert L.sr_range_shares(dn, inside)["above_valid_share"] == 0.0
    with pytest.raises(ValueError):
        L.sr_range_shares(dn, np.zeros(8, bool))


@pytest.mark.parametrize(
    ("platform", "band", "bit"),
    [
        ("landsat-5", "red", 2),
        ("landsat-7", "nir08", 3),
        ("landsat-5", "swir16", 4),
        ("landsat-7", "swir22", 6),
        ("landsat-8", "red", 3),
        ("landsat-9", "nir08", 4),
        ("landsat-8", "swir16", 5),
        ("landsat-9", "swir22", 6),
    ],
)
def test_radsat_band_bits(platform: str, band: str, bit: int) -> None:
    q = np.array([0, 1 << bit], np.uint16)
    assert L.radsat_ok(q, platform).tolist() == [True, False]


def test_radsat_unused_band_ignored() -> None:
    # TM/ETM+ band 1 (blue, bit 0) and OLI band 1 (coastal, bit 0) are not used by any index.
    q = np.array([1, 1 << 1], np.uint16)
    assert L.radsat_ok(q, "landsat-7", ("red", "nir08")).tolist() == [True, True]
    assert L.radsat_ok(q, "landsat-8", ("red", "nir08")).tolist() == [True, True]
    # OLI band 2 (blue) is bit 1; it is ignored unless blue is requested.
    assert L.radsat_ok(q, "landsat-8", ("blue",)).tolist() == [True, False]


def test_radsat_dropped_pixel_l47_only_and_terrain_occlusion_l89_only() -> None:
    dropped = np.array([1 << 9], np.uint16)
    occl = np.array([1 << 11], np.uint16)
    assert L.radsat_ok(dropped, "landsat-7").tolist() == [False]
    assert L.radsat_ok(dropped, "landsat-8").tolist() == [True]
    assert L.radsat_ok(occl, "landsat-8").tolist() == [False]
    assert L.radsat_ok(occl, "landsat-5").tolist() == [True]


def test_radsat_errors() -> None:
    with pytest.raises(TypeError):
        L.radsat_ok(np.zeros(2, np.float32), "landsat-8")
    with pytest.raises(ValueError):
        L.radsat_ok(np.zeros(2, np.uint16), "sentinel-2")
    with pytest.raises(ValueError):
        L.radsat_ok(np.zeros(2, np.uint16), "landsat-8", ("thermal",))


SYN_TABLE = {"red": (2.0, 0.1), "nir08": (0.5, 0.0), "swir16": (1.0, -0.01), "swir22": (3.0, 0.2)}


def _refl() -> dict[str, np.ndarray]:
    return {b: np.array([0.1, np.nan, 0.3], np.float32) for b in L.LS_BANDS}


def test_harmonise_none_is_identity_for_all_platforms() -> None:
    for p in ("landsat-5", "landsat-7", "landsat-8", "landsat-9"):
        out = L.harmonise(_refl(), p, "none")
        for b in L.LS_BANDS:
            np.testing.assert_array_equal(out[b], _refl()[b])


def test_harmonise_roy_transforms_tm_etm_only_and_propagates_nan() -> None:
    for p in ("landsat-5", "landsat-7"):
        out = L.harmonise(_refl(), p, "roy2016_ols", SYN_TABLE)
        assert out["red"].dtype == np.float32
        assert out["red"][0] == pytest.approx(0.1 * 2.0 + 0.1)
        assert out["swir22"][2] == pytest.approx(0.3 * 3.0 + 0.2)
        assert all(np.isnan(out[b][1]) for b in L.LS_BANDS)
    for p in ("landsat-8", "landsat-9"):
        out = L.harmonise(_refl(), p, "roy2016_ols", SYN_TABLE)
        np.testing.assert_array_equal(out["red"], _refl()["red"])


def test_harmonise_errors() -> None:
    with pytest.raises(ValueError):
        L.harmonise(_refl(), "landsat-7", "nonsense")
    with pytest.raises(ValueError):
        L.harmonise(_refl(), "landsat-7", "roy2016_ols")  # no table


PROV = "# paper: synthetic\n# table: 2\n# regression: OLS\n# direction: ETM+ to OLI\n"


def _csv(body: str = "") -> str:
    return (
        PROV + "band,slope,intercept\n" + (body or "\n".join(f"{b},1.5,0.01" for b in L.LS_BANDS))
    )


def test_load_roy_table(tmp_path) -> None:
    p = tmp_path / "t.csv"
    p.write_text(_csv())
    assert L.load_roy_table(p)["red"] == (1.5, 0.01)
    p.write_text(_csv("red,1,0"))
    with pytest.raises(ValueError, match="no coefficients"):
        L.load_roy_table(p)
    p.write_text(PROV + "band,gain\nred,1\n")
    with pytest.raises(ValueError, match="columns"):
        L.load_roy_table(p)


def test_load_roy_table_needs_provenance(tmp_path) -> None:
    p = tmp_path / "t.csv"
    p.write_text("band,slope,intercept\n" + "\n".join(f"{b},1,0" for b in L.LS_BANDS))
    with pytest.raises(ValueError, match="provenance"):
        L.load_roy_table(p)
    p.write_text(_csv().replace("OLS", "RMA"))
    with pytest.raises(ValueError, match="OLS"):
        L.load_roy_table(p)
    p.write_text(_csv().replace("ETM+ to OLI", "OLI to ETM+"))
    with pytest.raises(ValueError, match="direction"):
        L.load_roy_table(p)
