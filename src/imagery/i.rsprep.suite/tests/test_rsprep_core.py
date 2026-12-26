##############################################################################
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
##############################################################################
"""Unit tests for the pure NumPy/SciPy i.rsprep.* algorithmic core."""

import json
import math
import os
import sys

import numpy as np
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import rsprep_core as rc

S2_LAM = [
    0.443,
    0.490,
    0.560,
    0.665,
    0.705,
    0.740,
    0.783,
    0.842,
    0.865,
    0.945,
    1.375,
    1.610,
    2.190,
]


def test_parse_landsat_mtl():
    text = """GROUP = IMAGE_ATTRIBUTES
    SPACECRAFT_ID = Landsat_8
    SENSOR_ID = OLI_TIRS
    DATE_ACQUIRED = 2024-06-01
    SUN_ELEVATION = 60.0
    SUN_AZIMUTH = 150.0
    GROUP = RADIANCE_AND_REFLECTANCE_METADATA
    REFLECTANCE_MULT_BAND_2 = 2.0E-05
    REFLECTANCE_ADD_BAND_2 = -0.1
    RADIANCE_MULT_BAND_4 = 1.1E-02
    RADIANCE_ADD_BAND_4 = 0.05
    """
    meta = rc.parse_landsat_mtl(text)
    assert meta["sensor"] == "landsat8_oli"
    assert abs(meta["sza_deg"] - 30.0) < 1e-6
    assert meta["calibration"]["B2"]["mode"] == "reflectance"
    assert abs(meta["calibration"]["B2"]["gain"] - 2e-5) < 1e-9
    assert meta["calibration"]["B4"]["mode"] == "radiance"
    assert meta["earth_sun_distance"] > 0.99
    norm = rc.normalize_scene_meta(meta)
    assert len(norm["wavelengths_um"]) == 7  # PAN excluded


def test_parse_sentinel2_xml():
    text = """<n1:Level-1C_User_Product xmlns:n1="https://psd-14.sentinel2.eo.esa.int/PSD/User_Product_Level-1C.xsd">
      <n1:General_Info><SENSING_TIME>2024-06-01T10:20:30.000Z</SENSING_TIME></n1:General_Info>
      <n1:Geometric_Info>
        <Tile_Angles><Mean_Sun_Angle><ZENITH_ANGLE>28.5</ZENITH_ANGLE>
        <AZIMUTH_ANGLE>152.3</AZIMUTH_ANGLE></Mean_Sun_Angle></Tile_Angles>
      </n1:Geometric_Info>
      <n1:Image_Data_Info><QUANTIFICATION_VALUE unit="none">10000</QUANTIFICATION_VALUE>
        <RADIO_ADD_OFFSET band_id="9">-1000</RADIO_ADD_OFFSET>
      </n1:Image_Data_Info>
    </n1:Level-1C_User_Product>"""
    meta = rc.parse_sentinel2_xml(text)
    assert meta["sensor"] == "sentinel2_msi"
    assert abs(meta["sza_deg"] - 28.5) < 1e-6
    assert abs(meta["solar_azimuth_deg"] - 152.3) < 1e-6
    assert abs(meta["calibration"]["B8A"]["offset"] - 0.1) < 1e-9


def test_calibration_quantified_and_saturation():
    dn = np.full((8, 8, 2), 2000.0, dtype=np.float32)
    dn[0, 0, 0] = -9999.0
    dn[1, 1, 1] = 65535.0
    out, sat = rc.calibrate_bands(
        dn, gains=1.0, offsets=0.0, quantification=10000.0, saturation_dn=65535.0
    )
    assert abs(float(out[4, 4, 0]) - 0.2) < 1e-5
    assert out[0, 0, 0] == rc.NODATA
    assert sat[1, 1]
    assert not sat[4, 4]


def test_calibration_esun_roundtrip():
    radiance = 80.0
    esun = 1930.0
    sza = 30.0
    rho = rc.radiance_to_toa_reflectance(radiance, esun, sza, 1.0)
    dn = np.full((4, 4, 1), radiance, dtype=np.float32)
    out, _ = rc.calibrate_bands(dn, gains=1.0, esun=esun, sza_deg=sza)
    assert abs(float(out[0, 0, 0]) - rho) < 1e-6
    expected = math.pi * 80.0 / (1930.0 * math.cos(math.radians(30.0)))
    assert abs(float(out[0, 0, 0]) - expected) < 1e-6


def test_cloud_shadow_snow_water():
    toa = np.full((40, 40, len(S2_LAM)), 0.15, dtype=np.float32)
    i = {b: k for k, b in enumerate(S2_LAM)}
    toa[:, :, i[0.842]] = 0.35  # NIR: vegetation background
    toa[:, :, i[0.560]] = 0.12  # green
    toa[:, :, i[1.375]] = 0.0  # clear cirrus background
    toa[0:6, :, i[1.375]] = 0.04  # cirrus cloud
    toa[10:16, :, :] = 0.65  # bright white cloud
    toa[18:24, :, i[0.560]] = 0.08  # dark non-water ground for shadow
    toa[18:24, :, i[0.842]] = 0.10
    toa[26:32, :, i[0.560]] = 0.45  # snow (high NDSI, high NIR)
    toa[26:32, :, i[1.610]] = 0.03
    toa[26:32, :, i[0.842]] = 0.45
    toa[34:38, :, i[0.560]] = 0.25  # open water
    toa[34:38, :, i[0.842]] = 0.08
    qa, cloud, shadow, snow = rc.classify_qa(
        toa,
        S2_LAM,
        sza_deg=30.0,
        solar_azimuth_deg=0.0,
        cloud_height_m=400.0,
        pixel_size_m=30.0,
    )
    assert np.all(qa[0:6, :] == rc.QA_CODES["cirrus"])
    assert np.all(cloud[10:16, :])
    assert np.all(snow[26:32, :])
    assert np.all(qa[34:38, :] == rc.QA_CODES["water"])
    assert shadow.sum() > 0
    assert np.all(qa[cloud] == rc.QA_CODES["cloud"])


def test_qa_scl_override():
    toa = np.full((10, 10, len(S2_LAM)), 0.15, dtype=np.float32)
    scl = np.full((10, 10), 4, dtype=np.float32)
    scl[0:3, :] = 9  # high cloud
    scl[3:5, :] = 3  # shadow
    scl[5:7, :] = 11  # snow
    qa, cloud, shadow, snow = rc.classify_qa(toa, S2_LAM, qa_band=scl, qa_type="scl")
    assert np.all(cloud[0:3, :])
    assert not np.any(cloud[3:, :])
    assert np.all(shadow[3:5, :])
    assert np.all(snow[5:7, :])


def test_phase_correlation_shift():
    ref = np.zeros((48, 48), dtype=np.float32)
    ref[12:30, 10:28] = 0.7
    ref[20:24, 20:30] = 0.3
    mov = np.roll(np.roll(ref, 3, axis=0), -4, axis=1)
    dy, dx = rc.estimate_shift(ref, mov)
    assert abs(dy - (-3.0)) < 0.2
    assert abs(dx - 4.0) < 0.2


def test_polynomial_fit_and_warp():
    dst = np.array([[0, 0], [0, 20], [20, 0], [20, 20], [10, 10]], float)
    src = dst + np.array([2.0, -1.5])
    coeffs, rmse = rc.fit_polynomial(dst, src, order=1)
    assert rmse < 1e-8
    data = np.zeros((24, 24), dtype=np.float32)
    data[5:15, 5:15] = 1.0
    warped = rc.warp_polynomial(data, coeffs, order=1, resample="nearest")
    assert warped[8, 8] == 1.0  # src = dst + (2, -1.5)


def test_rpc_orthorectify_and_parse():
    rpc_text = """LINE_OFF = 10.0
LINE_SCALE = 10.0
SAMP_OFF = 10.0
SAMP_SCALE = 10.0
LAT_OFF = 0.0
LAT_SCALE = 1.0
LONG_OFF = 0.0
LONG_SCALE = 1.0
HEIGHT_OFF = 0.0
HEIGHT_SCALE = 1000.0
LINE_NUM_COEFF_1 = 0.0
LINE_NUM_COEFF_2 = 1.0
SAMP_NUM_COEFF_1 = 0.0
SAMP_NUM_COEFF_3 = 1.0
"""
    # Fill remaining coefficients explicitly
    for prefix in (
        "LINE_NUM_COEFF",
        "LINE_DEN_COEFF",
        "SAMP_NUM_COEFF",
        "SAMP_DEN_COEFF",
    ):
        for i in range(1, 21):
            key = "{}_{}".format(prefix, i)
            if key not in rpc_text:
                rpc_text += "\n{} = {}".format(
                    key, 1.0 if "DEN" in prefix and i == 1 else 0.0
                )
    rpc = rc.parse_rpc(rpc_text)
    lat, lon = np.meshgrid(
        np.linspace(-0.4, 0.4, 5), np.linspace(-0.4, 0.4, 5), indexing="ij"
    )
    img = np.full((21, 21), 0.37, dtype=np.float32)
    out = rc.rpc_orthorectify(img, rpc, lon, lat, 0.0)
    assert out.shape == (5, 5)
    assert np.allclose(out, 0.37)
    far = rc.rpc_orthorectify(img, rpc, lon + 50.0, lat, 0.0)
    assert np.all(far == rc.NODATA)


def test_bowtie_correct():
    data = np.full((60, 30), 0.2, dtype=np.float32)
    data[10:20, :] = 0.5
    out = rc.bowtie_correct(data, scan_length=40, overlap_pixels=10)
    assert out.shape == data.shape
    assert abs(float(out[10, 15]) - 0.5) < 0.05
    assert abs(float(out[0, 15]) - 0.2) < 1e-6


def test_topographic_corrections():
    dem = np.ones((32, 32), dtype=np.float32) * 100.0
    dem[8:24, 8:24] = 200.0
    rho = np.full((32, 32, 2), 0.20, dtype=np.float32)
    for method in ("c", "scc", "cos", "minnaert"):
        corr, cos_i = rc.topographic_correct(
            rho, dem, sza_deg=35.0, solar_azimuth_deg=180.0, method=method
        )
        assert corr.shape == rho.shape
        assert np.all(corr[corr > -9000] >= 0)
        assert float(np.nanmin(cos_i)) > -1.0
        assert float(np.nanmax(cos_i)) <= 1.0
    # Sun-facing slope should receive less correction than away-facing slope
    corr, cos_i = rc.topographic_correct(
        rho, dem, sza_deg=35.0, solar_azimuth_deg=180.0, method="c"
    )
    assert corr[24, 16, 0] > corr[8, 16, 0]  # south-facing vs north-facing edge


def test_mosaic_methods():
    a = np.full((24, 24, 2), 0.20, dtype=np.float32)
    b = np.full((24, 24, 2), 0.40, dtype=np.float32)
    a[:, 12:] = rc.NODATA
    b[:, :12] = rc.NODATA
    for method in ("feather", "average", "seamline"):
        out = rc.mosaic_bands([a, b], method=method, feather_px=4)
        assert out.shape == (24, 24, 2)
        assert abs(float(out[12, 11, 0]) - 0.20) < 1e-4
        assert abs(float(out[12, 12, 0]) - 0.40) < 1e-4
        assert np.all(out > -9000)


def test_histogram_match_and_crop():
    ref = np.full((10, 10, 2), 0.5, dtype=np.float32)
    src = np.full((10, 10, 2), 0.2, dtype=np.float32)
    matched = rc.histogram_match(src, ref)
    assert abs(float(np.mean(matched)) - 0.5) < 1e-4
    cropped = rc.crop_bands(src, rows=(2, 6), cols=(3, 8))
    assert cropped.shape == (4, 5, 2)


@pytest.mark.parametrize("method", ["brovey", "ihs", "hpf", "sfim"])
def test_pansharp_methods(method):
    ms = np.full((10, 10, 3), 0.20, dtype=np.float32)
    ms[4:6, 4:6, :] = 0.15
    pan = np.full((20, 20), 0.25, dtype=np.float32)
    fused = rc.pansharp(ms, pan, method=method)
    assert fused.shape == (20, 20, 3)
    assert abs(float(np.mean(fused)) - 0.20) < 0.03
    q = rc.pansharp_quality(ms, fused, pan)
    assert len(q["bias"]) == 3
    assert q["ergas_like"] >= 0


def test_scene_qa():
    data = np.full((10, 10, 3), 0.2, dtype=np.float32)
    qa = np.zeros((10, 10), dtype=np.float32)
    qa[0:2, :] = 5
    aot = np.full((10, 10), 0.25, dtype=np.float32)
    report = rc.scene_qa(data, qa_map=qa, aot=aot)
    assert report["valid_pixel_pct"] == 100.0
    assert abs(report["cloud_pct"] - 20.0) < 1e-6
    assert report["aot550_median"] == 0.25
