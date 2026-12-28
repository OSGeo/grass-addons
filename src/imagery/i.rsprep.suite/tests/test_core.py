##############################################################################
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
##############################################################################
"""Unit tests for the physical core of the i.rsprep.suite GRASS addon."""

import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import physac_core as pc  # noqa: E402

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


def make_lut(sza=30.0, vza=5.0, wavelengths=None):
    return pc.AtmosphericLUT.build(
        wavelengths=wavelengths or S2_LAM,
        sza_deg=sza,
        vza_deg=vza,
        rel_az_deg=0.0,
        aerosol_model="continental",
    )


def test_atmosphere_params_monotonicity():
    lam = np.array([0.482, 0.655, 0.865, 0.945, 1.375, 2.20])
    low = pc.atmosphere_params(lam, 0.05, 1.0, 300, 0, 30, 5, 0)
    high = pc.atmosphere_params(lam, 0.60, 1.0, 300, 0, 30, 5, 0)
    # Scattering-dominated window bands respond monotonically to AOT; the
    # 0.945 and 1.375 um bands are saturated by water vapor where absorbing
    # aerosol attenuation reduces path radiance.
    vis_swir = [0, 1, 2, 5]
    assert np.all(high[0][vis_swir] > low[0][vis_swir]), (
        "path radiance should increase with AOT"
    )
    assert np.all(high[1] < low[1]), "transmission should decrease with AOT"
    assert np.all(high[2] > low[2]), "spherical albedo should increase with AOT"

    dry = pc.atmosphere_params(lam, 0.15, 0.5, 300, 0, 30, 5, 0)
    wet = pc.atmosphere_params(lam, 0.15, 3.5, 300, 0, 30, 5, 0)
    i945 = 3
    assert wet[1][i945] < 0.7 * dry[1][i945], (
        "940 nm band should be strongly WV-sensitive"
    )
    assert wet[1][0] > 0.9 * dry[1][0], "visible band should be weakly WV-sensitive"

    sea = pc.atmosphere_params(0.482, 0.15, 2.0, 300, 0, 30, 5, 0)
    mtn = pc.atmosphere_params(0.482, 0.15, 2.0, 300, 3000, 30, 5, 0)
    assert mtn[3] < sea[3], "Rayleigh optical depth should decrease with elevation"


def test_lut_interpolation_and_serialization(tmp_path):
    lut = make_lut()
    ra, T, S = lut.params_at(0.27, 1.8, 450.0)
    exact = pc.atmosphere_params(np.array(S2_LAM), 0.27, 1.8, 300, 450, 30, 5, 0)
    np.testing.assert_allclose(ra.ravel(), exact[0], rtol=0.05, atol=2e-4)
    np.testing.assert_allclose(T.ravel(), exact[1], rtol=0.05, atol=2e-4)
    np.testing.assert_allclose(S.ravel(), exact[2], rtol=0.05, atol=2e-4)

    path = str(tmp_path / "lut.json")
    lut.save_json(path)
    loaded = pc.AtmosphericLUT.load_json(path)
    np.testing.assert_allclose(loaded.params_at(0.27, 1.8, 450.0)[1], T, rtol=1e-9)


def test_forward_inverse_roundtrip():
    lut = make_lut()
    rho_s = np.linspace(0.02, 0.65, len(S2_LAM)).reshape(1, 1, -1)
    ra, T, S = lut.params_at(0.25, 2.0, 100.0)
    toa = pc.forward_toa(rho_s, ra, T, S)
    inv = pc.invert_toa(toa, ra, T, S)
    np.testing.assert_allclose(inv, rho_s, rtol=1e-6, atol=1e-6)


@pytest.mark.parametrize("wv_true", [0.5, 1.0, 2.0, 3.5, 5.0])
def test_water_vapor_retrieval(wv_true):
    lut = make_lut()
    rho_s = np.full((12, 12, len(S2_LAM)), 0.22, dtype=np.float64)
    ra, T, S = lut.params_at(0.15, wv_true, 0.0)
    toa = pc.forward_toa(rho_s, ra, T, S)
    est, ok = pc.retrieve_water_vapor(
        toa,
        S2_LAM,
        lut,
        aot550=0.15,
        abs_um=0.945,
        win_left_um=0.865,
        win_right_um=1.610,
    )
    assert np.all(ok)
    assert abs(float(np.nanmedian(est)) - wv_true) < max(0.05, 0.02 * wv_true)


def test_water_vapor_nodata_mask():
    lut = make_lut()
    rho_s = np.full((8, 8, len(S2_LAM)), 0.22)
    ra, T, S = lut.params_at(0.15, 2.0, 0.0)
    toa = pc.forward_toa(rho_s, ra, T, S).astype(np.float32)
    toa[2:4, 2:4, :] = pc.NODATA
    est, ok = pc.retrieve_water_vapor(
        toa,
        S2_LAM,
        lut,
        aot550=0.15,
        abs_um=0.945,
        win_left_um=0.865,
        win_right_um=1.610,
    )
    assert not np.any(ok[2:4, 2:4])
    assert np.all(est[2:4, 2:4] == pc.NODATA)
    assert abs(float(np.nanmedian(est[ok])) - 2.0) < 0.05


def test_aot_ddv_retrieval():
    lut = make_lut()
    aot_true = 0.35
    rho_s = np.full((40, 40, len(S2_LAM)), 0.22)
    # Dark dense vegetation patch in the center: SWIR surface ~0.03, high NDVI
    rho_s[12:28, 12:28, :] = 0.20
    rho_s[12:28, 12:28, 7] = 0.45  # NIR 0.842
    rho_s[12:28, 12:28, 11] = 0.04  # SWIR 1.610
    rho_s[12:28, 12:28, 12] = 0.04  # SWIR 2.190
    rho_s[12:28, 12:28, 1] = 0.010  # blue 0.490 (DDV ratio ~0.25 * SWIR)
    rho_s[12:28, 12:28, 2] = 0.014  # green 0.560 (DDV ratio ~0.35 * SWIR)
    rho_s[12:28, 12:28, 3] = 0.012  # red 0.665 (DDV ratio ~0.30 * SWIR)
    ra, T, S = lut.params_at(aot_true, 2.0, 0.0)
    toa = pc.forward_toa(rho_s, ra, T, S)
    est, dark, info = pc.retrieve_aot_ddv(
        toa,
        S2_LAM,
        lut,
        wv=2.0,
        smooth_sigma_px=8.0,
    )
    assert info["dark_count"] > 50
    assert abs(float(np.median(est[dark])) - aot_true) < 0.10
    assert np.all(est > 0)


def test_cirrus_detect_and_correct():
    rgb = np.full((20, 20, 4), 0.18, dtype=np.float32)
    cirrus = np.zeros((20, 20), dtype=np.float32)
    cirrus[0:6, :] = 0.05  # thick cirrus
    cirrus[6:12, :] = 0.018  # thin cirrus
    conf, flags = pc.cirrus_detect(cirrus, t_low=0.01, t_high=0.03)
    assert np.all(flags[0:6, :] == 2)
    assert np.all(flags[6:12, :] == 1)
    assert np.all(flags[12:, :] == 0)
    corrected = pc.cirrus_correct(rgb, [0.49, 0.66, 0.86, 2.19], conf, thick_flag=flags)
    assert np.all(corrected[6:12, :, 0] < rgb[6:12, :, 0]), (
        "thin cirrus should be reduced"
    )
    assert np.all(corrected[12:, :, 0] == rgb[12:, :, 0]), "clear pixels unchanged"
    assert np.all(corrected[0:6, :, 0] == pc.NODATA), "thick cirrus flagged as NoData"


def test_adjacency_correction():
    from scipy.ndimage import gaussian_filter

    lut = make_lut()
    aot = 0.24
    true_rho = np.full((64, 64, len(S2_LAM)), 0.05, dtype=np.float32)
    true_rho[:, 32:, :] = 0.55  # sharp bright/dark boundary
    sigma_px = (0.0025 * 786000.0) / (2.0 * 30.0)
    bg = np.empty_like(true_rho)
    for b in range(true_rho.shape[-1]):
        bg[..., b] = 0.7 * gaussian_filter(
            true_rho[..., b], sigma=sigma_px, mode="nearest"
        ) + 0.3 * gaussian_filter(true_rho[..., b], sigma=2 * sigma_px, mode="nearest")
    approximate_rho = (0.85 * true_rho + 0.15 * bg).astype(np.float32)
    corrected, fraction = pc.adjacency_correction(
        approximate_rho,
        lut,
        aot=aot,
        wv=2.0,
        elevation_m=0.0,
        pixel_size_m=30.0,
        sensor_altitude_m=786000.0,
        iterations=3,
    )
    assert np.all(fraction > 0)
    assert np.all(fraction < 0.75)
    err_before = float(np.mean(np.abs(approximate_rho[..., 0] - true_rho[..., 0])))
    err_after = float(np.mean(np.abs(corrected[..., 0] - true_rho[..., 0])))
    assert err_after < err_before * 0.5, (
        "adjacency deconvolution should reduce boundary error"
    )


def test_quac_correct():
    rng = np.random.default_rng(42)
    rho_s = rng.uniform(0.03, 0.55, size=(50, 50, 4)).astype(np.float32)
    offset, gain = 0.06, 0.75
    toa = (offset + gain * rho_s).astype(np.float32)
    toa[0:3, 0:3, :] = pc.NODATA
    corrected, stats = pc.quac_correct(toa)
    assert np.all(corrected[0:3, 0:3, :] == pc.NODATA)
    assert abs(float(np.median(corrected[10:, 10:, 0] - rho_s[10:, 10:, 0]))) < 0.03
    assert len(stats["gains"]) == 4
