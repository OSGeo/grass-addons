##############################################################################
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
##############################################################################
"""Tests for the fused full-chain suite, solar ephemeris and CRS auto-adaptation."""

import json
import os
import sys

import numpy as np
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from raster_io import open_raster, read_band, write_tif

import physac_core as pc
import rsprep_auto as ra
import rsprep_core as rc
import rsprep_crs as crs_util
import rsprep_fusion as fusion
import rsprep_mock as mock
from rsprep_mock import FakeGrass, call_addon, install_fake_grass, uninstall_fake_grass


def _write_tif(
    path, arr, crs="EPSG:32650", res=10.0, origin=(549980.0, 3350020.0), desc=""
):
    if arr.ndim == 3:
        arr = np.moveaxis(arr, -1, 0)
    write_tif(path, arr, origin=origin, res=res, crs=crs, desc=desc)


def test_solar_geometry_accuracy_real_sentinel2():
    """Ephemeris estimate matches Sentinel-2 official mean sun angles."""
    est = rc.estimate_sun_geometry(
        30.269239064673375, 117.53292047336113, "2024-08-23T02:59:25.301429Z"
    )
    assert abs(est["sza_deg"] - 25.39365975) < 0.2
    assert abs(est["solar_azimuth_deg"] - 134.35293133) < 0.2
    assert 0.96 < est["earth_sun_distance"] < 0.99


def test_plan_geometry_from_geotiff_without_metadata(tmp_path):
    """Zero-metadata scene still obtains accurate solar geometry."""
    d = tmp_path / "S2A_MSIL1C_20240823T025925_T50RNU"
    d.mkdir()
    for band in ("B2", "B3", "B4", "B8"):
        _write_tif(
            str(d / ("T50RNU_" + band + ".tif")), np.full((8, 8), 0.15, np.float32)
        )
    plan = ra.build_auto_plan(str(d))
    est = plan["geometry_estimate"]
    assert est["source"] == "solar_ephemeris"
    assert abs(est["sza_deg"] - 25.4) < 0.5
    assert abs(est["solar_azimuth_deg"] - 134.4) < 0.5
    assert "solar geometry estimated" in plan["fallbacks"]["metadata"]


def test_crs_detection_and_equality(tmp_path):
    p1, p2 = str(tmp_path / "u50.tif"), str(tmp_path / "u33.tif")
    _write_tif(p1, np.full((6, 6), 0.2, np.float32), crs="EPSG:32650")
    _write_tif(p2, np.full((6, 6), 0.2, np.float32), crs="EPSG:32633")
    c1 = crs_util.detect_input_crs([p1])
    c2 = crs_util.detect_input_crs([p2])
    assert c1["epsg"] == 32650
    assert c2["epsg"] == 32633
    assert not crs_util.crs_equal(c1, c2)
    assert crs_util.crs_equal(c1, crs_util.detect_input_crs([p1]))
    assert crs_util.temp_location_needed(c1, {"crs": c2["crs"]})
    assert not crs_util.temp_location_needed(c1, {"crs": c1["crs"]})


def test_reproject_geotiff(tmp_path):
    src = str(tmp_path / "u50.tif")
    dst = str(tmp_path / "u33.tif")
    _write_tif(src, np.full((12, 12), 0.25, np.float32), crs="EPSG:32650")
    crs_util.reproject_geotiff(src, dst, "EPSG:32633")
    with open_raster(dst) as s:
        assert s.crs.to_epsg() == 32633
        assert s.count == 1
        arr = s.read(1)
        assert np.mean(arr[arr > -9000]) == pytest.approx(0.25, abs=1e-4)


def test_generic_role_wavelength_inference(tmp_path):
    """Unknown sensors get spectral roles and water-vapour/cirrus capability."""
    d = tmp_path / "custom"
    d.mkdir()
    for name, w in (
        ("scene_blue.tif", 0.49),
        ("scene_green.tif", 0.56),
        ("scene_red.tif", 0.665),
        ("scene_nir.tif", 0.842),
        ("scene_wvp.tif", 0.945),
        ("scene_cirrus.tif", 1.375),
    ):
        _write_tif(str(d / name), np.full((6, 6), 0.15, np.float32))
    plan = ra.build_auto_plan(str(d))
    assert plan["sensor"] == "generic"
    assert plan["wavelengths"] == sorted(plan["wavelengths"])
    assert 0.945 in plan["wavelengths"]
    assert 1.375 in plan["wavelengths"]
    assert plan["sensor_config"]["wv_capable"] is True
    assert plan["sensor_config"]["cirrus_um"] == pytest.approx(1.375)


@pytest.mark.parametrize(
    "name",
    [
        "gfen1_wfv",
        "gfen1_pms",
        "zy3_mux",
        "worldview2",
        "planetscope",
        "spot7",
        "hj2_ccd",
        "sentinel2_l2a",
        "modis_aqua",
    ],
)
def test_extended_sensor_presets(name):
    cfg = pc.load_sensor_config(name)
    assert cfg["name"] == name
    assert len(cfg["bands"]) >= 4
    assert all(0.3 < b["wavelength_um"] < 3.0 for b in cfg["bands"])


def test_physical_correct_cube_matches_core():
    wl = [0.49, 0.56, 0.665, 0.842, 0.865, 0.945, 1.375, 1.61, 2.19]
    rng = np.random.default_rng(7)
    data = rng.uniform(0.08, 0.3, (12, 12, len(wl))).astype(np.float32)
    lut = pc.AtmosphericLUT.build(wavelengths=wl, sza_deg=25.4, vza_deg=0.0)
    ra_, T, S = lut.params_at(0.15, 3.5, 0.0)
    out, qa = fusion.pc.physical_correct_cube(
        data, wl, sza_deg=25.4, aot=0.15, wv=3.5, lut=lut
    )
    expected = pc.invert_toa(data, ra_, T, S)
    low_t = T[0] < 0.03
    assert low_t[wl.index(1.375)], (
        "1.375 um cirrus band must be flagged low-transmission"
    )
    np.testing.assert_allclose(
        out[..., ~low_t],
        np.where(low_t, pc.NODATA, expected)[..., ~low_t],
        rtol=1e-5,
        atol=1e-5,
    )
    assert np.all(out[..., low_t] == pc.NODATA)
    assert np.all(qa == 1.0)


def test_fused_scene_matches_pipeline_accuracy():
    """Fused engine reproduces the validated synthetic full-chain RMSE."""
    fixture_root = os.environ.get("RSPREP_TEST_FIXTURES", "")
    src = os.path.join(fixture_root, "auto_client") if fixture_root else ""
    truth_path = (
        os.path.join(fixture_root, "tif", "surf_true_B3.tif") if fixture_root else ""
    )
    if not (fixture_root and os.path.isdir(src) and os.path.isfile(truth_path)):
        pytest.skip("optional synthetic client fixture not present")
    res = fusion.fused_scene(
        src,
        {"sensor": "auto", "atm_method": "physical"},
        {},
        set(),
        "test_fused",
        gs=None,
        export_dir=None,
        write_grass=False,
    )
    truth = read_band(truth_path).astype(np.float64)
    idx = res["band_names"].index("B3")
    est = res["cube"][..., idx].astype(np.float64)
    clear = (truth > -9000) & (res["qa_map"] == 0)
    rmse = float(np.sqrt(np.mean((est[clear] - truth[clear]) ** 2)))
    assert rmse < 0.002
    assert res["prov"]["wv_median_g_cm2"] == pytest.approx(2.07, abs=0.1)


def test_suite_module_end_to_end_mock(tmp_path, monkeypatch):
    """i.rsprep.suite runs end-to-end and delivers GeoTIFF + QA + manifest."""
    d = tmp_path / "S2A_MSIL1C_20240823T025925_T50RNU"
    d.mkdir()
    for band in ("B2", "B3", "B4", "B8", "B8A", "B9", "B11", "B12"):
        _write_tif(
            str(d / ("T50RNU_" + band + ".tif")), np.full((12, 12), 1500.0, np.float32)
        )
    out = tmp_path / "results"
    monkeypatch.setenv(crs_util.TEMP_RUN_ENV, "1")
    install_fake_grass()
    try:
        call_addon(
            "i.rsprep.suite",
            {
                "input": str(d),
                "output": str(out),
                "export_dir": str(out),
                "sensor": "auto",
            },
        )
    finally:
        uninstall_fake_grass()
    assert (out / "manifest.json").is_file()
    assert (out / "suite_results_qa.html").is_file()
    manifest = rc.load_scene_meta(str(out / "manifest.json"))
    assert manifest["engine"] == "i.rsprep.suite (fused)"
    assert len(manifest["exported_geotiffs"]) >= 4
