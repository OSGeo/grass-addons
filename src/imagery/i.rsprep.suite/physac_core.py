############################################################################
#
# LIBRARY:       physac_core.py (shared library)
# AUTHOR(S):    LanQi
# ORGANIZATION: School of Gannan Normal University
# ADVISOR:      Associate Professor Wang Dehui from Gannan Normal University
# PURPOSE:      Shared physical core for the GRASS i.rsprep.suite module.
# VERSION:      1.0.0
# COPYRIGHT:    (C) 2026 LanQi (School of Gannan Normal University）
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
# LICENSE:      GPL-2.0-or-later (see LICENSE)
#
############################################################################
"""Shared physical core for the GRASS i.rsprep.suite module.

Implements a parameterized 6S/MODTRAN-like radiative transfer LUT and the
retrieval algorithms needed for:
  * water vapor column retrieval (APDA-style, 940 nm absorption band)
  * aerosol optical depth retrieval (DDV dark-target + LUT inversion)
  * cirrus detection and thin-cirrus correction (1.38 um band)
  * adjacency effect correction (atmospheric point spread function)
  * coupled physical inversion (FLAASH/ATCOR-like workflow)
  * scene-adaptive fast correction (QUAC-style empirical line)

All arrays are float32/float64 with shape (rows, cols, bands). NoData is
represented by NODATA (-9999.0) or NaN. The module depends only on NumPy and
SciPy so it can be used both inside GRASS addons and standalone for testing.

Note on physics: the LUT is an analytic, parameterized approximation of 6S /
MODTRAN outputs (Rayleigh + Angstrom aerosol + water-vapor + ozone absorption,
single scattering with a multiple-scattering enhancement, diffuse transmission
and spherical albedo). It reproduces 6S magnitudes and parameter sensitivities
without shipping the MODTRAN/6S executables. Users who have 6S or Py6S can
replace the LUT tables with exact radiative-transfer runs via the LUT API.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
from dataclasses import dataclass
from typing import Dict, Iterable, Optional, Sequence, Tuple

import numpy as np
from scipy.interpolate import RegularGridInterpolator
from scipy.ndimage import gaussian_filter

NODATA = -9999.0

# Aerosol models: Angstrom exponent (550 nm), single scattering albedo,
# Henyey-Greenstein asymmetry parameter.
AEROSOL_MODELS: dict[str, dict[str, float]] = {
    "continental": {"alpha": 1.30, "omega0": 0.92, "g": 0.62, "backscatter": 0.20},
    "maritime": {"alpha": 0.70, "omega0": 0.99, "g": 0.72, "backscatter": 0.18},
    "urban": {"alpha": 1.20, "omega0": 0.87, "g": 0.60, "backscatter": 0.22},
    "desert": {"alpha": 0.40, "omega0": 0.95, "g": 0.65, "backscatter": 0.20},
    "biomass": {"alpha": 1.80, "omega0": 0.90, "g": 0.62, "backscatter": 0.20},
}

# Water vapor absorption coefficient k(lam) [1 / (g/cm^2)] parameterized as
# Gaussian bands in micrometers. The 940 nm amplitude and the 1.61/2.19 um
# window continuum were calibrated against GRASS i.atcorr (6S) total
# transmittances and the Sen2Cor L2A WVP/AOT reference for S2A_50RNU_20240823.
WV_ABSORPTION_BANDS = (
    (0.720, 0.015, 0.012),
    (0.820, 0.018, 0.018),
    (0.940, 0.030, 0.390),
    (1.130, 0.035, 0.220),
    (1.380, 0.045, 2.200),
    (1.610, 0.120, 0.0059),
    (1.880, 0.060, 2.600),
    (2.190, 0.180, 0.0159),
)

# Ozone Chappuis-band absorption coefficient [1 / DU]
OZONE_ABSORPTION = (0.600, 0.060, 1.2e-4)


def k_wv(lam_um: float | np.ndarray) -> float | np.ndarray:
    """Water vapor absorption coefficient per unit column water vapor."""
    lam = np.asarray(lam_um, dtype=np.float64)
    k = np.zeros_like(lam)
    for center, sigma, amp in WV_ABSORPTION_BANDS:
        k += amp * np.exp(-0.5 * ((lam - center) / sigma) ** 2)
    return float(k) if k.ndim == 0 else k


def k_ozone(lam_um: float | np.ndarray) -> float | np.ndarray:
    """Ozone Chappuis absorption coefficient per Dobson Unit."""
    center, sigma, amp = OZONE_ABSORPTION
    lam = np.asarray(lam_um, dtype=np.float64)
    k = amp * np.exp(-0.5 * ((lam - center) / sigma) ** 2)
    return float(k) if k.ndim == 0 else k


def tau_rayleigh(
    lam_um: float | np.ndarray, elevation_m: float = 0.0
) -> float | np.ndarray:
    """Rayleigh optical depth at sea level scaled by site pressure."""
    lam = np.asarray(lam_um, dtype=np.float64)
    tau = 0.008569 * lam**-4 * (1.0 + 0.0113 * lam**-2 + 0.00013 * lam**-4)
    z = np.clip(np.asarray(elevation_m, dtype=np.float64), -500.0, 8000.0)
    pr = np.maximum((1.0 - 2.25577e-5 * z) ** 5.25588, 0.25)
    out = tau * pr
    return float(out) if out.ndim == 0 else out


def pressure_ratio(elevation_m: float) -> float:
    """Atmospheric pressure relative to sea level (barometric formula)."""
    z = min(max(float(elevation_m), -500.0), 8000.0)
    return max((1.0 - 2.25577e-5 * z) ** 5.25588, 0.25)


def _phase_rayleigh(cos_theta: float | np.ndarray) -> float | np.ndarray:
    return 3.0 / (16.0 * math.pi) * (1.0 + cos_theta**2)


def _phase_hg(cos_theta: float | np.ndarray, g: float) -> float | np.ndarray:
    return (1.0 - g**2) / (4.0 * math.pi * (1.0 + g**2 - 2.0 * g * cos_theta) ** 1.5)


def scattering_angle_cos(sza_deg: float, vza_deg: float, rel_az_deg: float) -> float:
    """Cosine of the scattering angle for a TOA path (sun->pixel->sensor)."""
    sza = math.radians(sza_deg)
    vza = math.radians(vza_deg)
    phi = math.radians(rel_az_deg)
    mu_s = max(math.cos(sza), 0.05)
    mu_v = max(math.cos(vza), 0.05)
    return -(mu_s * mu_v + math.sin(sza) * math.sin(vza) * math.cos(phi))


def atmosphere_params(
    lam_um: float | np.ndarray,
    aot550: float,
    wv_gcm2: float,
    ozone_du: float,
    elevation_m: float,
    sza_deg: float,
    vza_deg: float,
    rel_az_deg: float,
    aerosol_model: str = "continental",
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return (rho_atm, T, S, tau_total, T_dir) for one or more wavelengths.

    rho_atm : path reflectance (atmospheric intrinsic reflectance)
    T       : total two-way transmission T_down * T_up
    S       : atmospheric spherical albedo
    tau_total: total vertical optical depth
    T_dir   : direct two-way transmission exp(-tau/mu_s - tau/mu_v)
    """
    model = AEROSOL_MODELS.get(aerosol_model, AEROSOL_MODELS["continental"])
    alpha, omega_a, g_a = model["alpha"], model["omega0"], model["g"]
    backscatter = model.get("backscatter", 0.28)
    lam = np.asarray(lam_um, dtype=np.float64)
    z_arr = np.asarray(elevation_m, dtype=np.float64)
    aerosol_scale = np.exp(-z_arr / 1200.0)
    wv_scale = np.exp(-np.maximum(z_arr, 0.0) / 2000.0)

    tau_r = tau_rayleigh(lam, elevation_m)
    tau_a = (
        np.asarray(aot550, dtype=np.float64) * (lam / 0.55) ** (-alpha) * aerosol_scale
    )
    tau_w = k_wv(lam) * np.asarray(wv_gcm2, dtype=np.float64) * wv_scale
    tau_o = k_ozone(lam) * float(ozone_du)
    tau = tau_r + tau_a + tau_w + tau_o

    # Effective single scattering albedo and phase function of the mixture
    scat = tau_r + tau_a * omega_a
    omega = np.divide(
        scat, tau_r + tau_a, out=np.ones_like(tau), where=(tau_r + tau_a) > 1e-9
    )
    g_eff = g_a * np.divide(
        tau_a * omega_a, scat, out=np.zeros_like(tau), where=scat > 1e-9
    )
    cos_theta = scattering_angle_cos(sza_deg, vza_deg, rel_az_deg)
    # Two-term aerosol phase function: strongly forward HG lobe plus an
    # isotropic/backscatter component (real aerosols scatter back towards the
    # sensor more than a pure HG phase function predicts).
    phase_a = (1.0 - backscatter) * _phase_hg(cos_theta, g_a) + backscatter / (
        4.0 * math.pi
    )
    phase = (
        tau_r * _phase_rayleigh(cos_theta) + tau_a * omega_a * phase_a
    ) / np.maximum(scat, 1e-9)

    mu_s = max(math.cos(math.radians(sza_deg)), 0.05)
    mu_v = max(math.cos(math.radians(vza_deg)), 0.05)
    airmass = 1.0 / mu_s + 1.0 / mu_v

    tau_abs = tau_w + tau_o + tau_a * (1.0 - omega_a)
    # Single-scattering path reflectance + bounded multiple-scattering factor.
    # Photons scattered along the sun-to-sensor path are additionally attenuated
    # by absorption; the mean slant attenuation keeps clear-sky TOA near zero in
    # strong water-vapor bands (1.38/1.88 um) while leaving window bands nearly
    # unchanged.
    absorb_path = np.exp(-0.25 * tau_abs * airmass)
    ss = (
        math.pi
        * mu_s
        * omega
        * phase
        * (1.0 - np.exp(-tau * airmass))
        / (mu_s + mu_v)
        * absorb_path
    )
    tau_s = tau_r + tau_a
    ms = np.clip(1.0 + 0.45 * tau_s - 0.08 * tau_s**2, 1.0, 2.2)
    rho_atm = np.clip(ss * ms, 0.0, 0.95)

    t_dir_s = np.exp(-tau / mu_s)
    t_dir_v = np.exp(-tau / mu_v)
    # Forward-scattering fraction of a single-scattered photon continuing
    # towards the ground/sensor: (1 + g)/2 by the Henyey-Greenstein phase
    # function, scaled by the two-stream diffusion efficiency (0.53) fitted to
    # 6S total transmittances across 0.49-2.19 um.
    diffuse_frac = 0.60 * omega * (1.0 + g_eff)
    absorb_s = np.exp(-tau_abs / mu_s)
    absorb_v = np.exp(-tau_abs / mu_v)
    # Diffuse transmission must not be boosted by the multiple-scattering
    # factor used for path radiance, otherwise total transmission can increase
    # with aerosol load, violating energy conservation and 6S monotonicity.
    t_down = t_dir_s + (1.0 - np.exp(-tau_s / mu_s)) * diffuse_frac * absorb_s
    t_up = t_dir_v + (1.0 - np.exp(-tau_s / mu_v)) * diffuse_frac * absorb_v
    T = np.clip(t_down * t_up, 1e-4, 1.0)
    S = np.clip((1.0 - np.exp(-2.0 * tau_s)) * diffuse_frac * ms, 0.0, 0.6)
    return rho_atm, T, S, tau, t_dir_s * t_dir_v


_LUT_MEM_CACHE: dict[str, AtmosphericLUT] = {}
_LUT_MEM_MAX = 8


def _lut_mem_put(key: str, lut: AtmosphericLUT) -> None:
    """Bounded in-memory LUT cache (FIFO eviction)."""
    if key in _LUT_MEM_CACHE:
        return
    if len(_LUT_MEM_CACHE) >= _LUT_MEM_MAX:
        _LUT_MEM_CACHE.pop(next(iter(_LUT_MEM_CACHE)))
    _LUT_MEM_CACHE[key] = lut


def _lut_cache_dir() -> str:
    """ASCII-only disk cache directory for LUT tables (Windows/GDAL-safe)."""
    candidates = [
        os.environ.get("PHYSAC_TMPDIR"),
        os.environ.get("TEMP"),
        os.environ.get("TMP"),
        tempfile.gettempdir(),
    ]
    for c in candidates:
        if not c:
            continue
        p = os.path.abspath(c)
        while os.path.basename(p).startswith("grass8-"):
            p = os.path.dirname(p)
        if p.isascii() and os.path.isdir(p):
            d = os.path.join(p, "rsprep_lut_cache")
            try:
                os.makedirs(d, exist_ok=True)
                return d
            except OSError:
                continue
    return ""


@dataclass
class AtmosphericLUT:
    """Trilinear-interpolable LUT of (rho_atm, T, S) over AOT, WV, elevation."""

    wavelengths: np.ndarray
    aot_grid: np.ndarray
    wv_grid: np.ndarray
    elev_grid: np.ndarray
    rho_atm: np.ndarray  # (na, nw, nz, nb)
    T: np.ndarray
    S: np.ndarray
    sza_deg: float
    vza_deg: float
    rel_az_deg: float
    ozone_du: float
    aerosol_model: str
    _interp: (
        tuple[RegularGridInterpolator, RegularGridInterpolator, RegularGridInterpolator]
        | None
    ) = None

    def __post_init__(self) -> None:
        self.wavelengths = np.asarray(self.wavelengths, dtype=np.float64)
        self.aot_grid = np.asarray(self.aot_grid, dtype=np.float64)
        self.wv_grid = np.asarray(self.wv_grid, dtype=np.float64)
        self.elev_grid = np.asarray(self.elev_grid, dtype=np.float64)
        grid = (self.aot_grid, self.wv_grid, self.elev_grid)
        self._interp = tuple(
            RegularGridInterpolator(grid, tbl, bounds_error=False, fill_value=None)
            for tbl in (self.rho_atm, self.T, self.S)
        )

    @classmethod
    def build(
        cls,
        wavelengths: Sequence[float],
        sza_deg: float,
        vza_deg: float = 0.0,
        rel_az_deg: float = 0.0,
        ozone_du: float = 300.0,
        aerosol_model: str = "continental",
        aot_grid: Sequence[float] | None = None,
        wv_grid: Sequence[float] | None = None,
        elev_grid: Sequence[float] | None = None,
    ) -> AtmosphericLUT:
        """Build (or reuse a cached) analytic 6S/MODTRAN-like parameter LUT.

        The same (wavelengths, geometry, grids) combination is frequently needed
        several times within one scene (APDA water vapor, DDV AOT, physical
        inversion) and across repeated runs of the same sensor/geometry. Exact
        float64 tables are cached in memory and on disk so repeated builds are
        instantaneous with bit-for-bit identical results.
        """
        aot_g = np.asarray(
            aot_grid if aot_grid is not None else np.linspace(0.0, 2.0, 41),
            dtype=np.float64,
        )
        wv_g = np.asarray(
            wv_grid if wv_grid is not None else np.linspace(0.0, 6.0, 25),
            dtype=np.float64,
        )
        elev_g = np.asarray(
            elev_grid if elev_grid is not None else np.linspace(0.0, 4000.0, 9),
            dtype=np.float64,
        )
        lam = np.asarray(wavelengths, dtype=np.float64)
        key_src = json.dumps(
            [
                lam.tolist(),
                float(sza_deg),
                float(vza_deg),
                float(rel_az_deg),
                float(ozone_du),
                str(aerosol_model),
                aot_g.tolist(),
                wv_g.tolist(),
                elev_g.tolist(),
            ],
            separators=(",", ":"),
        )
        key = hashlib.sha256(key_src.encode("utf-8")).hexdigest()[:24]

        lut = _LUT_MEM_CACHE.get(key)
        if lut is not None:
            return lut

        cache_dir = _lut_cache_dir()
        npz_path = os.path.join(cache_dir, key + ".npz") if cache_dir else ""
        if npz_path and os.path.isfile(npz_path):
            try:
                with np.load(npz_path) as z:
                    rho_atm, T, S = z["rho_atm"], z["T"], z["S"]
                lut = cls(
                    wavelengths=lam,
                    aot_grid=aot_g,
                    wv_grid=wv_g,
                    elev_grid=elev_g,
                    rho_atm=rho_atm,
                    T=T,
                    S=S,
                    sza_deg=sza_deg,
                    vza_deg=vza_deg,
                    rel_az_deg=rel_az_deg,
                    ozone_du=ozone_du,
                    aerosol_model=aerosol_model,
                )
                _lut_mem_put(key, lut)
                return lut
            except Exception:
                pass

        na, nw, nz, nb = aot_g.size, wv_g.size, elev_g.size, lam.size
        # Fully vectorized over (AOT, WV, elevation, bands) in one pass:
        # identical formulas to atmosphere_params(), without 9,225 Python calls.
        lam4 = np.broadcast_to(lam[None, None, None, :], (na, nw, nz, nb))
        aot4 = aot_g[:, None, None, None]
        wv4 = wv_g[None, :, None, None]
        z4 = elev_g[None, None, :, None]
        rho_atm, T, S, _, _ = atmosphere_params(
            lam4,
            aot4,
            wv4,
            float(ozone_du),
            z4,
            sza_deg,
            vza_deg,
            rel_az_deg,
            aerosol_model,
        )
        lut = cls(
            wavelengths=lam,
            aot_grid=aot_g,
            wv_grid=wv_g,
            elev_grid=elev_g,
            rho_atm=rho_atm,
            T=T,
            S=S,
            sza_deg=sza_deg,
            vza_deg=vza_deg,
            rel_az_deg=rel_az_deg,
            ozone_du=ozone_du,
            aerosol_model=aerosol_model,
        )
        if npz_path:
            try:
                tmp = npz_path + ".{}.tmp".format(os.getpid())
                np.savez(tmp, rho_atm=rho_atm, T=T, S=S)
                Path(tmp).replace(npz_path)
            except Exception:
                pass
        _lut_mem_put(key, lut)
        return lut

    def params_at(
        self,
        aot: np.ndarray | float,
        wv: np.ndarray | float,
        elev: np.ndarray | float,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Interpolate (rho_atm, T, S) for arbitrary per-pixel atmospheric state.

        Returns arrays of shape (..., nb) where nb is the number of bands.
        """
        a = np.asarray(aot, dtype=np.float64)
        w = np.asarray(wv, dtype=np.float64)
        z = np.asarray(elev, dtype=np.float64)
        a = np.clip(a, self.aot_grid[0], self.aot_grid[-1])
        w = np.clip(w, self.wv_grid[0], self.wv_grid[-1])
        z = np.clip(z, self.elev_grid[0], self.elev_grid[-1])
        pts = np.stack(np.broadcast_arrays(a, w, z), axis=-1)
        assert self._interp is not None
        return tuple(fn(pts) for fn in self._interp)  # type: ignore[return-value]

    def path_radiance_at(
        self,
        aot: np.ndarray | float,
        wv: np.ndarray | float,
        elev: np.ndarray | float,
        bands: Sequence[int] | None = None,
    ) -> np.ndarray:
        """Evaluate only ``rho_atm`` (path radiance), avoiding T/S interpolation.

        Used by APDA bisection where only path radiance is needed on each
        iteration; numerically identical to ``params_at(...)[0]``. Passing
        ``bands`` restricts interpolation to a few spectral channels via a
        cached narrow-band interpolator, avoiding full-cube interpolation.
        """
        a = np.clip(
            np.asarray(aot, dtype=np.float64), self.aot_grid[0], self.aot_grid[-1]
        )
        w = np.clip(np.asarray(wv, dtype=np.float64), self.wv_grid[0], self.wv_grid[-1])
        z = np.clip(
            np.asarray(elev, dtype=np.float64), self.elev_grid[0], self.elev_grid[-1]
        )
        pts = np.stack(np.broadcast_arrays(a, w, z), axis=-1)
        if bands is not None:
            key = tuple(int(b) for b in bands)
            cache = getattr(self, "_band_path_interp", None)
            if cache is None:
                cache = {}
                self._band_path_interp = cache
            fn = cache.get(key)
            if fn is None:
                grid = (self.aot_grid, self.wv_grid, self.elev_grid)
                fn = RegularGridInterpolator(
                    grid,
                    self.rho_atm[..., list(key)],
                    bounds_error=False,
                    fill_value=None,
                )
                cache[key] = fn
            return fn(pts)
        assert self._interp is not None
        return self._interp[0](pts)

    def to_dict(self) -> dict:
        return {
            "wavelengths": self.wavelengths.tolist(),
            "aot_grid": self.aot_grid.tolist(),
            "wv_grid": self.wv_grid.tolist(),
            "elev_grid": self.elev_grid.tolist(),
            "rho_atm": self.rho_atm.tolist(),
            "T": self.T.tolist(),
            "S": self.S.tolist(),
            "sza_deg": self.sza_deg,
            "vza_deg": self.vza_deg,
            "rel_az_deg": self.rel_az_deg,
            "ozone_du": self.ozone_du,
            "aerosol_model": self.aerosol_model,
        }

    @classmethod
    def from_dict(cls, d: dict) -> AtmosphericLUT:
        return cls(
            wavelengths=np.asarray(d["wavelengths"]),
            aot_grid=np.asarray(d["aot_grid"]),
            wv_grid=np.asarray(d["wv_grid"]),
            elev_grid=np.asarray(d["elev_grid"]),
            rho_atm=np.asarray(d["rho_atm"]),
            T=np.asarray(d["T"]),
            S=np.asarray(d["S"]),
            sza_deg=float(d["sza_deg"]),
            vza_deg=float(d.get("vza_deg", 0.0)),
            rel_az_deg=float(d.get("rel_az_deg", 0.0)),
            ozone_du=float(d.get("ozone_du", 300.0)),
            aerosol_model=d.get("aerosol_model", "continental"),
        )

    def save_json(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh)

    @classmethod
    def load_json(cls, path: str) -> AtmosphericLUT:
        with open(path, "r", encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))


def invert_toa(
    rho_toa: np.ndarray,
    rho_atm: np.ndarray,
    T: np.ndarray,
    S: np.ndarray,
    clip: tuple[float, float] = (0.0, 1.2),
) -> np.ndarray:
    """Invert 6S/MODTRAN TOA relation rho_toa = rho_atm + T*rho_s/(1 - S*rho_s)."""
    delta = np.asarray(rho_toa, dtype=np.float64) - rho_atm
    rho_s = delta / (T + S * delta)
    return np.clip(rho_s, clip[0], clip[1])


def forward_toa(
    rho_s: np.ndarray,
    rho_atm: np.ndarray,
    T: np.ndarray,
    S: np.ndarray,
) -> np.ndarray:
    """Forward 6S/MODTRAN TOA reflectance for a Lambertian surface."""
    return rho_atm + T * rho_s / np.maximum(1.0 - S * rho_s, 0.05)


def nearest_band(
    wavelengths: Sequence[float], target_um: float, tolerance: float = 0.08
) -> int | None:
    """Find the band index closest to target_um within tolerance."""
    lam = np.asarray(wavelengths, dtype=np.float64)
    if lam.size == 0:
        return None
    idx = int(np.argmin(np.abs(lam - target_um)))
    return idx if abs(lam[idx] - target_um) <= tolerance else None


def valid_mask(data: np.ndarray) -> np.ndarray:
    """Boolean mask of finite, non-NODATA pixels across all bands."""
    return np.all(np.isfinite(data) & (data > NODATA + 1.0), axis=-1)


def retrieve_water_vapor(
    rho_toa: np.ndarray,
    wavelengths: Sequence[float],
    lut: AtmosphericLUT,
    aot550: float = 0.15,
    elevation_m: float | np.ndarray = 0.0,
    abs_um: float = 0.940,
    win_left_um: float = 0.865,
    win_right_um: float = 1.020,
    iterations: int = 12,
    wv_bounds: tuple[float, float] = (0.0, 8.0),
) -> tuple[np.ndarray, np.ndarray]:
    """APDA-style column water vapor retrieval [g/cm^2] and validity mask.

    Uses the 940 nm absorption band with linear continuum interpolation from
    the two flanking window bands, iteratively removing path radiance and
    differential transmission with the shared atmospheric LUT.
    """
    idx_abs = nearest_band(wavelengths, abs_um, 0.05)
    idx_l = nearest_band(wavelengths, win_left_um, 0.06)
    flat_continuum = win_right_um <= win_left_um + 0.02
    idx_r = idx_l if flat_continuum else nearest_band(wavelengths, win_right_um, 0.07)
    if None in (idx_abs, idx_l, idx_r):
        raise ValueError(
            "Sensor lacks the 940 nm absorption band or its flanking window bands"
        )

    lam = np.asarray(wavelengths, dtype=np.float64)
    assert idx_abs is not None
    assert idx_l is not None
    assert idx_r is not None
    if flat_continuum:
        # Flat continuum across the NIR plateau (e.g. Sentinel-2 B8A -> B9),
        # following Makarau et al. (2017); avoids the surface spectral-slope
        # bias introduced by a distant SWIR window such as 1.61 um.
        w = 1.0
    else:
        w = (lam[idx_r] - lam[idx_abs]) / max(lam[idx_r] - lam[idx_l], 1e-6)
        w = float(np.clip(w, 0.0, 1.0))

    r_abs = rho_toa[..., idx_abs].astype(np.float64)
    r_l = rho_toa[..., idx_l].astype(np.float64)
    r_r = rho_toa[..., idx_r].astype(np.float64)
    ok = np.isfinite(r_abs) & np.isfinite(r_l) & np.isfinite(r_r)
    ok &= (r_abs > NODATA + 1.0) & (r_l > NODATA + 1.0) & (r_r > NODATA + 1.0)
    ok &= (r_abs > 0.0) & (r_l > 0.0) & (r_r > 0.0)

    k_abs = float(k_wv(lam[idx_abs]))
    k_cont = w * float(k_wv(lam[idx_l])) + (1.0 - w) * float(k_wv(lam[idx_r]))
    if k_abs - k_cont < 0.05:
        raise ValueError("Absorption band is too weak for water vapor retrieval")

    # Build the APDA differential-absorption ratio curve over the LUT WV grid.
    # Using the LUT directly (rather than a closed-form Beer-Lambert law)
    # keeps the inversion self-consistent with the full forward model.
    aot_grid = np.full_like(lut.wv_grid, float(aot550))
    _, T_grid, S_grid = lut.params_at(aot_grid, lut.wv_grid, np.zeros_like(lut.wv_grid))
    rho_guess = 0.25
    c_grid = T_grid * rho_guess / (1.0 - S_grid * rho_guess)
    ratio_curve = c_grid[:, idx_abs] / (
        w * c_grid[:, idx_l] + (1.0 - w) * c_grid[:, idx_r]
    )
    order = np.argsort(ratio_curve)
    ratio_sorted = ratio_curve[order]
    wv_sorted = lut.wv_grid[order]
    # WV-ascending curve for evaluating the forward ratio at a candidate column
    wv_order = np.argsort(lut.wv_grid)
    wv_asc = lut.wv_grid[wv_order]
    ratio_asc = ratio_curve[wv_order]

    z = np.broadcast_to(np.asarray(elevation_m, dtype=np.float64), r_abs.shape)
    aot = np.full(r_abs.shape, float(aot550), dtype=np.float64)
    # Fixed-point iteration can diverge for wet atmospheres because path
    # radiance in the 940 nm band decreases with water vapor; solve instead by
    # monotonic bisection on R_obs(wv) - R_model(wv) = 0.
    lo = np.full(r_abs.shape, wv_bounds[0], dtype=np.float64)
    hi = np.full(r_abs.shape, wv_bounds[1], dtype=np.float64)
    tri = (idx_abs, idx_l, idx_r)
    for _ in range(iterations):
        mid = 0.5 * (lo + hi)
        mid_col = mid * np.exp(-z / 2000.0)
        ra3 = lut.path_radiance_at(aot, mid_col, z, bands=tri)
        c_abs = r_abs - ra3[..., 0]
        continuum = w * (r_l - ra3[..., 1]) + (1.0 - w) * (r_r - ra3[..., 2])
        ratio_obs = np.divide(
            c_abs, continuum, out=np.full_like(c_abs, np.nan), where=continuum > 1e-4
        )
        ratio_model = np.interp(mid_col, wv_asc, ratio_asc)
        # Both R_obs and R_model decrease with WV, but R_obs decreases faster
        # because path radiance in the absorption band is also attenuated;
        # hence R_obs > R_model means the true column is drier than mid.
        go_wet = ratio_obs < ratio_model
        lo = np.where(go_wet, mid, lo)
        hi = np.where(go_wet, hi, mid)
    wv = np.clip(0.5 * (lo + hi), wv_bounds[0], wv_bounds[1])
    wv = np.where(ok, wv, np.nan)

    out = np.where(ok, wv, NODATA).astype(np.float32)
    return out, ok


def retrieve_aot_ddv(
    rho_toa: np.ndarray,
    wavelengths: Sequence[float],
    lut: AtmosphericLUT,
    wv: np.ndarray | float = 2.0,
    elevation_m: float | np.ndarray = 0.0,
    aerosol_model: str = "continental",
    swir_surface_ratio: float = 1.0,
    blue_ratio: float = 0.25,
    green_ratio: float = 0.35,
    red_ratio: float = 0.30,
    swir_toa_range: tuple[float, float] = (0.01, 0.08),
    ndvi_min: float = 0.25,
    smooth_sigma_px: float = 25.0,
) -> tuple[np.ndarray, np.ndarray, dict]:
    """DDV dark-target AOT (550 nm) retrieval with per-pixel LUT inversion.

    Returns (aot_full_scene, dark_mask, info). Dark dense vegetation pixels are
    selected by SWIR TOA reflectance and NDVI; their visible surface reflectance
    is linked to SWIR surface reflectance by Kaufman-style empirical ratios.
    A smoothed field plus scene median fills non-dark pixels.
    """
    idx_blue = nearest_band(wavelengths, 0.48, 0.06)
    idx_green = nearest_band(wavelengths, 0.56, 0.07)
    idx_red = nearest_band(wavelengths, 0.66, 0.06)
    idx_nir = nearest_band(wavelengths, 0.84, 0.08)
    idx_swir = nearest_band(wavelengths, 2.10, 0.25)
    if idx_swir is None:
        idx_swir = nearest_band(wavelengths, 1.61, 0.15)
    if idx_blue is None or idx_red is None or idx_swir is None:
        raise ValueError(
            "Sensor lacks blue/red/SWIR bands required for DDV AOT retrieval"
        )

    h, w, nb = rho_toa.shape
    valid = valid_mask(rho_toa)
    r_swir = rho_toa[..., idx_swir].astype(np.float64)
    dark = valid & (r_swir >= swir_toa_range[0]) & (r_swir <= swir_toa_range[1])
    if idx_nir is not None and idx_red is not None:
        r_nir = rho_toa[..., idx_nir].astype(np.float64)
        r_red = rho_toa[..., idx_red].astype(np.float64)
        ndvi = np.divide(
            r_nir - r_red,
            r_nir + r_red,
            out=np.zeros_like(r_nir),
            where=(r_nir + r_red) > 1e-4,
        )
        dark &= ndvi > ndvi_min

    z = np.broadcast_to(np.asarray(elevation_m, dtype=np.float64), (h, w))
    wv_arr = np.broadcast_to(np.asarray(wv, dtype=np.float64), (h, w))
    aot_grid = lut.aot_grid
    aot_dark = np.full((h, w), np.nan, dtype=np.float64)

    n_dark = int(np.count_nonzero(dark))
    if n_dark > 0:
        # First guess of SWIR surface reflectance using a low-AOT atmospheric state
        ra0, T0, _ = lut.params_at(np.full((h, w), 0.1), wv_arr, z)
        swir_surf = np.clip(
            (r_swir - ra0[..., idx_swir]) / T0[..., idx_swir], 0.005, 0.15
        )
        swir_surf = swir_surface_ratio * swir_surf
        ratios = {idx_blue: blue_ratio, idx_red: red_ratio}
        if idx_green is not None:
            ratios[idx_green] = green_ratio
        surf_target = {}
        for b, ratio in ratios.items():
            surf_target[b] = np.clip(ratio * swir_surf, 0.0, 0.15)

        # Vectorized AOT grid search over dark pixels
        ys, xs = np.where(dark)
        obs_bands = (
            [idx_blue, idx_red]
            + ([idx_green] if idx_green is not None else [])
            + [idx_swir]
        )
        weights = [1.0, 1.0] + ([0.7] if idx_green is not None else []) + [0.8]
        sse = np.zeros((ys.size, aot_grid.size), dtype=np.float64)
        for ii, aot_val in enumerate(aot_grid):
            ra, T, S = lut.params_at(
                np.full((ys.size,), aot_val), wv_arr[ys, xs], z[ys, xs]
            )
            for b, wt in zip(obs_bands, weights):
                rho_s = (
                    surf_target[b][ys, xs] if b in surf_target else swir_surf[ys, xs]
                )
                pred = forward_toa(rho_s, ra[..., b], T[..., b], S[..., b])
                sse[:, ii] += wt * (pred - rho_toa[ys, xs, b].astype(np.float64)) ** 2
        best = np.argmin(sse, axis=1)
        aot_dark[ys, xs] = aot_grid[best]

    med = float(np.nanmedian(aot_dark)) if n_dark > 0 else 0.15
    if n_dark > 0:
        num = gaussian_filter(
            np.nan_to_num(aot_dark, nan=0.0), sigma=smooth_sigma_px, mode="nearest"
        )
        den = gaussian_filter(
            (~np.isnan(aot_dark)).astype(np.float64),
            sigma=smooth_sigma_px,
            mode="nearest",
        )
        field = np.divide(num, den, out=np.full_like(num, med), where=den > 1e-4)
        field = np.where(np.isnan(aot_dark), 0.35 * field + 0.65 * med, aot_dark)
        field = np.clip(field, float(aot_grid[0]), float(aot_grid[-1]))
    else:
        field = np.full((h, w), med, dtype=np.float64)
    field = np.where(valid, field, NODATA).astype(np.float32)
    return (
        field,
        dark,
        {"dark_count": n_dark, "aot_median": med, "aerosol_model": aerosol_model},
    )


def cirrus_detect(
    rho_1380: np.ndarray,
    t_low: float = 0.010,
    t_high: float = 0.030,
) -> tuple[np.ndarray, np.ndarray]:
    """Cirrus confidence [0,1] and 3-level mask (0 clear, 1 thin, 2 thick).

    The 1.38 um band lies in a strong water-vapor absorption feature, so the
    surface contribution is negligible and TOA signal is dominated by high
    cirrus clouds (Gao et al., 2002).
    """
    r = np.asarray(rho_1380, dtype=np.float64)
    ok = np.isfinite(r) & (r > NODATA + 1.0)
    conf = np.clip((r - t_low) / max(t_high - t_low, 1e-6), 0.0, 1.0)
    conf = np.where(ok, conf, 0.0)
    flags = np.zeros(r.shape, dtype=np.uint8)
    flags[ok & (r > t_low)] = 1
    flags[ok & (r > t_high)] = 2
    return conf.astype(np.float32), flags


def cirrus_correct(
    rho_toa: np.ndarray,
    wavelengths: Sequence[float],
    cirrus_conf: np.ndarray,
    max_wavelength_um: float = 1.30,
    offset: float = 0.005,
    strength: float = 0.7,
    thick_flag: np.ndarray | None = None,
) -> np.ndarray:
    """Subtract estimated thin-cirrus TOA contribution from bands below 1.30 um.

    Heuristic linear decoupling using the 1.38 um cirrus band, following the
    operational Landsat-8/9 OLI B9 approach. Thick cirrus pixels are flagged
    (not repaired) when thick_flag is supplied.
    """
    out = np.array(rho_toa, dtype=np.float32, copy=True)
    lam = np.asarray(wavelengths, dtype=np.float64)
    conf = np.asarray(cirrus_conf, dtype=np.float64)
    signal = np.clip(conf * strength - offset, 0.0, None)
    for b, wl in enumerate(lam):
        if wl <= max_wavelength_um:
            # Cirrus transmittance effect decreases towards longer wavelengths
            wl_scale = float(np.clip(0.85 - 0.25 * (wl - 0.45), 0.3, 0.9))
            out[..., b] = np.clip(out[..., b] - signal * wl_scale, 0.0, None)
    if thick_flag is not None:
        thick = thick_flag >= 2
        if np.any(thick):
            out[thick] = NODATA
    return out


def adjacency_correction(
    rho_s: np.ndarray,
    lut: AtmosphericLUT,
    aot: np.ndarray | float,
    wv: np.ndarray | float,
    elevation_m: float | np.ndarray,
    pixel_size_m: float,
    sensor_altitude_m: float = 705000.0,
    aerosol_scale_height_m: float = 1200.0,
    adjacency_radius_m: float | None = None,
    max_fraction: float = 0.75,
    iterations: int = 3,
    aot_coeff: float = 0.60,
    ref_altitude_m: float = 700000.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Remove atmospheric adjacency (aureole) effect using a two-Gaussian PSF.

    Models TOA reflectance as a mixture of the target pixel and its
    PSF-weighted neighborhood: rho_mix = (1-f)*rho_target + f*rho_bg, with
    f = 1 - exp(-aot_coeff * AOT * H / H_ref), solved by fixed-point iteration
    against the 6S/MODTRAN forward model.
    """
    if rho_s.shape[-1] != len(lut.wavelengths):
        raise ValueError("Band count of rho_s does not match the LUT wavelengths")
    a = np.broadcast_to(np.asarray(aot, dtype=np.float64), rho_s.shape[:2])
    z = np.broadcast_to(np.asarray(elevation_m, dtype=np.float64), rho_s.shape[:2])
    w = np.broadcast_to(np.asarray(wv, dtype=np.float64), rho_s.shape[:2])

    # Clip before exp: non-finite / NODATA AOT fill values (-9999) would
    # otherwise raise a RuntimeWarning on overflow without changing results.
    scale = np.clip(
        a * (sensor_altitude_m / ref_altitude_m) * (aerosol_scale_height_m / 1200.0),
        0.0,
        50.0,
    )
    fraction = np.clip(1.0 - np.exp(-aot_coeff * scale), 0.0, max_fraction)
    radius = (
        adjacency_radius_m
        if adjacency_radius_m is not None
        else 0.0025 * sensor_altitude_m
    )
    sigma_px = max(radius / (2.0 * max(pixel_size_m, 1.0)), 0.3)

    rho_mix = np.asarray(rho_s, dtype=np.float64).copy()
    # Per-band validity: a strongly absorbed band (e.g. 1.375 um cirrus) may
    # be NODATA across the whole scene without zeroing the other bands.
    valid = np.isfinite(rho_mix) & (rho_mix > NODATA + 1.0)
    cur = np.where(valid, rho_mix, 0.0)
    f = fraction[..., None]
    # Jacobi deconvolution of rho_mix = (1 - f) * rho_true + f * PSF(rho_true)
    for _ in range(iterations):
        bg = np.empty_like(cur)
        for b in range(cur.shape[-1]):
            near = gaussian_filter(cur[..., b], sigma=sigma_px, mode="nearest")
            far = gaussian_filter(cur[..., b], sigma=2.0 * sigma_px, mode="nearest")
            bg[..., b] = 0.7 * near + 0.3 * far
        new = (rho_mix - f * bg) / np.maximum(1.0 - f, 1e-4)
        cur = np.where(valid, np.clip(new, 0.0, 1.2), 0.0)
    return np.where(valid, cur, NODATA).astype(np.float32), fraction.astype(np.float32)


def quac_correct(
    rho_toa: np.ndarray,
    dark_pct: float = 2.0,
    bright_pct: float = 98.0,
    bright_reflectance: float = 0.60,
    dark_reflectance: float = 0.02,
) -> tuple[np.ndarray, dict]:
    """QUAC-style scene-adaptive fast atmospheric correction.

    Estimates per-band additive path radiance and multiplicative gain from
    dark and bright percentiles of the scene (empirical line approximation of
    QUAC's scene-based smoothness constraint). Requires no meteorological data.
    """
    out = np.empty_like(rho_toa, dtype=np.float32)
    offsets = []
    gains = []
    for b in range(rho_toa.shape[-1]):
        band = rho_toa[..., b].astype(np.float64)
        ok = np.isfinite(band) & (band > NODATA + 1.0)
        vals = band[ok]
        if vals.size < 20:
            out[..., b] = NODATA
            offsets.append(np.nan)
            gains.append(np.nan)
            continue
        lo, hi = np.percentile(vals, [dark_pct, bright_pct])
        gain = (bright_reflectance - dark_reflectance) / max(hi - lo, 1e-4)
        corr = (band - lo) * gain + dark_reflectance
        out[..., b] = np.where(ok, np.clip(corr, 0.0, 1.2), NODATA)
        offsets.append(float(lo))
        gains.append(float(gain))
    return out, {"offsets": offsets, "gains": gains}


def physical_correct_cube(
    data: np.ndarray,
    wavelengths: Sequence[float],
    sza_deg: float,
    vza_deg: float = 0.0,
    rel_az_deg: float = 0.0,
    ozone_du: float = 300.0,
    aerosol_model: str = "continental",
    aot=0.15,
    wv=2.0,
    elevation_m=0.0,
    lut: AtmosphericLUT | None = None,
    cirrus_conf: np.ndarray | None = None,
    cirrus_flags: np.ndarray | None = None,
    cirrus_strength: float = 0.7,
    cloud_qa: np.ndarray | None = None,
    *,
    adjacency: bool = False,
    pixel_size_m: float = 30.0,
    sensor_altitude_m: float = 705000.0,
    adjacency_radius_m: float | None = None,
    method: str = "physical",
) -> tuple[np.ndarray, np.ndarray]:
    """Run atmospheric correction on a (H, W, B) TOA cube in one call.

    Shared across the physical atmospheric correction chain inside ``i.rsprep.suite`` so
    that both paths produce identical numerical results without duplicating
    the radiative-transfer orchestration. Returns ``(surface, qa)`` where qa is
    1 clear, 2 thin cirrus, 3 thick cirrus, NODATA for invalid pixels.
    """
    cube = np.asarray(data, dtype=np.float64)
    wl = [float(w) for w in wavelengths]
    shape = cube.shape[:2]
    qa = np.ones(shape, dtype=np.float32)
    if cirrus_flags is not None:
        qa = np.where(
            cirrus_flags == 2, 3.0, np.where(cirrus_flags == 1, 2.0, 1.0)
        ).astype(np.float32)
    if cirrus_conf is not None:
        cube = cirrus_correct(cube, wl, cirrus_conf, strength=cirrus_strength)
    if method == "quac":
        corrected, _ = quac_correct(cube)
        if cloud_qa is not None:
            corrected = np.where((cloud_qa <= 1)[..., None], corrected, NODATA)
        qa = np.where(valid_mask(cube), qa, NODATA).astype(np.float32)
        return corrected.astype(np.float32), qa

    if lut is None:
        lut = AtmosphericLUT.build(
            wavelengths=wl,
            sza_deg=float(sza_deg),
            vza_deg=float(vza_deg),
            rel_az_deg=float(rel_az_deg),
            ozone_du=float(ozone_du),
            aerosol_model=str(aerosol_model),
        )
    aot_arr = np.asarray(aot, dtype=np.float64)
    wv_arr = np.asarray(wv, dtype=np.float64)
    elev_arr = np.asarray(elevation_m, dtype=np.float64)
    ra, T, S = lut.params_at(aot_arr, wv_arr, elev_arr)
    corrected = invert_toa(cube, ra, T, S)
    # Strong absorption bands (e.g. 1.375 um cirrus with T ~ 1e-4) carry no
    # usable surface signal: TOA inversion is ill-posed and saturates at the
    # clip bound. Mark them NODATA instead of emitting invalid reflectance;
    # these bands are still consumed upstream for cirrus/cloud detection.
    corrected = np.where(T < 0.03, NODATA, corrected)
    valid = valid_mask(cube)
    if cirrus_flags is not None:
        valid &= cirrus_flags < 2
    if cloud_qa is not None:
        valid &= cloud_qa <= 1
    corrected = np.where(valid[..., None], corrected, NODATA).astype(np.float32)
    if adjacency:
        corrected, _ = adjacency_correction(
            corrected,
            lut,
            aot=aot_arr,
            wv=wv_arr,
            elevation_m=elev_arr,
            pixel_size_m=float(pixel_size_m),
            sensor_altitude_m=float(sensor_altitude_m),
            adjacency_radius_m=adjacency_radius_m,
        )
        corrected = np.where(valid[..., None], corrected, NODATA).astype(np.float32)
    qa = np.where(valid_mask(cube), qa, NODATA).astype(np.float32)
    return corrected, qa


def load_sensor_config(path: str) -> dict:
    """Load a JSON sensor definition (bands, wavelengths, geometry defaults)."""
    if str(path).strip().lower() == "generic":
        return {
            "name": "generic",
            "description": "Generic unspecified optical sensor",
            "bands": [],
            "pixel_size_m": 30.0,
            "sensor_altitude_m": 705000.0,
            "quantification": None,
            "saturation_dn": 65535.0,
            "wv_capable": False,
            "modality": "optical",
        }
    candidates = [path]
    here = os.path.dirname(os.path.abspath(__file__))
    roots = [os.path.join(here, "config"), os.path.join(here, "..", "config")]
    if os.environ.get("GISBASE"):
        roots.append(
            os.path.join(os.environ["GISBASE"], "etc", "i.rsprep.suite", "config")
        )
    for root in roots:
        candidates.append(os.path.join(root, path + ".json"))
        candidates.append(os.path.join(root, path))
    for c in candidates:
        if os.path.isfile(c):
            with open(c, "r", encoding="utf-8") as fh:
                return json.load(fh)
    raise FileNotFoundError("Sensor configuration not found: " + path)
