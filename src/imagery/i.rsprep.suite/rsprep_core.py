############################################################################
#
# LIBRARY:       rsprep_core.py (shared library)
# AUTHOR(S):    LanQi
# ORGANIZATION: School of Gannan Normal University
# ADVISOR:      Associate Professor Wang Dehui from Gannan Normal University
# PURPOSE:      Shared algorithmic core for the i.rsprep.* GRASS remote-sensing preprocessing chain.
# VERSION:      1.0.0
# COPYRIGHT:    (C) 2026 LanQi (School of Gannan Normal University）
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
# LICENSE:      GPL-2.0-or-later (see LICENSE)
#
############################################################################
"""Shared algorithmic core for the i.rsprep.* GRASS remote-sensing preprocessing chain.

Pure NumPy/SciPy implementation (plus stdlib XML/JSON and pyproj for CRS
transforms), designed to be imported by GRASS addon scripts and unit-tested
without a GRASS installation. All raster arrays use shape (rows, cols[, bands])
with NODATA = -9999.0 or NaN marking invalid pixels.

Sections:
  1. Scene metadata parsing (Landsat MTL.txt, Sentinel-2 MTD_MSIL1C.xml)
  2. Radiometric calibration (DN -> TOA radiance / reflectance)
  3. Cloud, cloud shadow, snow and water masking
  4. Geometric correction (phase correlation, polynomial warp, RPC ortho, bowtie)
  5. Topographic illumination correction (C, SCC, cosine, Minnaert)
  6. Cropping, colour balancing, feather/seamline mosaicking
  7. Pansharpening (Brovey, IHS, HPF, SFIM) and fusion diagnostics
  8. Quality assessment statistics
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy import ndimage
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from physac_core import NODATA, load_sensor_config, nearest_band, valid_mask

__all__ = [
    "PLUGIN_ACKNOWLEDGEMENT",
    "PLUGIN_ADVISOR",
    "PLUGIN_AUTHOR",
    "PLUGIN_LICENSE",
    "PLUGIN_ORGANIZATION",
    "PLUGIN_VERSION",
    "about_info",
    "bowtie_correct",
    "calibrate_bands",
    "classify_qa",
    "cloud_mask_spectral",
    "crop_bands",
    "dem_gradient",
    "dn_to_radiance",
    "earth_sun_distance_factor",
    "estimate_shift",
    "estimate_sun_geometry",
    "evaluate_polynomial",
    "fit_polynomial",
    "histogram_match",
    "load_scene_meta",
    "local_incidence",
    "mosaic_bands",
    "normalize_scene_meta",
    "pansharp",
    "pansharp_quality",
    "parse_landsat_mtl",
    "parse_rpc",
    "parse_sentinel2_xml",
    "radiance_to_toa_reflectance",
    "resample_to_shape",
    "rpc_evaluate",
    "rpc_orthorectify",
    "save_scene_meta",
    "scene_qa",
    "shadow_shift_mask",
    "snow_mask",
    "topographic_correct",
    "warp_polynomial",
    "water_mask",
]

# ---------------------------------------------------------------------------
# Plugin identity / "About" metadata (single source of truth: metadata.json)
# ---------------------------------------------------------------------------
PLUGIN_VERSION = "1.0.0"
PLUGIN_AUTHOR = "LanQi"
PLUGIN_ORGANIZATION = "School of Gannan Normal University"
PLUGIN_ADVISOR = "Associate Professor Wang Dehui from Gannan Normal University"
PLUGIN_ACKNOWLEDGEMENT = (
    "Acknowledgement: Thanks to Associate Professor Wang Dehui from Gannan "
    "Normal University for the guidance of this work."
)
PLUGIN_LICENSE = "GPL-2.0-or-later"
PLUGIN_COPYRIGHT = "Copyright (C) 2026 LanQi (School of Gannan Normal University）"


def about_info() -> dict:
    """Return plugin about-panel information (author, unit, advisor, version).

    Values default to the constants above and are refreshed from the bundled
    ``metadata.json`` when it is present next to the installed addon scripts.
    """
    info = {
        "name": "grass-rsprep-suite",
        "title": "i.rsprep.suite unified remote-sensing full-chain "
        "preprocessing plugin",
        "version": PLUGIN_VERSION,
        "author": PLUGIN_AUTHOR,
        "organization": PLUGIN_ORGANIZATION,
        "advisor": PLUGIN_ADVISOR,
        "acknowledgement": PLUGIN_ACKNOWLEDGEMENT,
        "copyright": PLUGIN_COPYRIGHT,
        "license": PLUGIN_LICENSE,
    }
    meta_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "metadata.json"
    )
    try:
        with open(meta_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        for key in info:
            if data.get(key):
                info[key] = data[key]
    except (OSError, ValueError):
        pass
    return info


# 20-term RPC00B monomial basis, exponents (i, j, k) of x^i * y^j * z^k,
# with x = normalised longitude, y = normalised latitude, z = normalised height.
RPC_TERMS: tuple[tuple[int, int, int], ...] = (
    (0, 0, 0),
    (0, 1, 0),
    (1, 0, 0),
    (0, 0, 1),
    (1, 1, 0),
    (0, 1, 1),
    (1, 0, 1),
    (2, 0, 0),
    (0, 2, 0),
    (0, 0, 2),
    (1, 1, 1),
    (3, 0, 0),
    (0, 3, 0),
    (0, 0, 3),
    (2, 1, 0),
    (2, 0, 1),
    (1, 2, 0),
    (0, 2, 1),
    (0, 1, 2),
    (1, 0, 2),
)

QA_CODES = {
    "clear": 0,
    "water": 1,
    "shadow": 2,
    "snow": 3,
    "cirrus": 4,
    "cloud": 5,
    "saturated": 6,
}


def _valid3d(data: np.ndarray) -> np.ndarray:
    """Per-element validity mask preserving the input shape (2D or 3D)."""
    a = np.asarray(data)
    return np.isfinite(a) & (a > NODATA + 1.0)


# ---------------------------------------------------------------------------
# 1. Scene metadata
# ---------------------------------------------------------------------------


def _num(value) -> float | None:
    if value is None:
        return None
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def parse_landsat_mtl(text: str) -> dict:
    """Parse a USGS Landsat MTL.txt file (Collection 1 or Collection 2)."""
    flat: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            flat[k.strip().upper()] = v.strip().strip('"')

    def get(*keys, default=None):
        for k in keys:
            if k in flat:
                return flat[k]
        return default

    sensor_id = (get("SENSOR_ID") or "").upper()
    spacecraft = (get("SPACECRAFT_ID") or "").upper()
    if "OLI-2" in sensor_id or "LANDSAT_9" in spacecraft:
        sensor = "landsat9_oli"
    elif "OLI" in sensor_id or "LANDSAT_8" in spacecraft:
        sensor = "landsat8_oli"
    elif "ETM" in sensor_id or "LANDSAT_7" in spacecraft:
        sensor = "landsat7_etm"
    elif "TM" in sensor_id or "LANDSAT_5" in spacecraft:
        sensor = "landsat5_tm"
    else:
        sensor = "landsat8_oli"

    elev = _num(get("SUN_ELEVATION"))
    sza = 90.0 - elev if elev is not None else None
    solar_az = _num(get("SUN_AZIMUTH"))
    date = get("DATE_ACQUIRED") or get("ACQUISITION_DATE")
    time = get("SCENE_CENTER_TIME")
    esd = _num(get("EARTH_SUN_DISTANCE"))
    if esd is None and date:
        try:
            esd = earth_sun_distance_factor(
                dt.date.fromisoformat(date).timetuple().tm_yday
            )
        except ValueError:
            esd = 1.0

    cfg = load_sensor_config(sensor)
    # MTL band numbers are physical sensor band numbers (e.g. 2 -> B2),
    # so derive them from the band name rather than list position.
    by_number = {
        int(b["name"][1:]): b
        for b in cfg["bands"]
        if b["name"].startswith("B") and b["name"][1:].isdigit()
    }

    calibration: dict[str, dict] = {}
    for idx in range(1, 12):
        band = by_number.get(idx)
        if band is None:
            continue
        rm = _num(get(f"REFLECTANCE_MULT_BAND_{idx}"))
        ra = _num(get(f"REFLECTANCE_ADD_BAND_{idx}"))
        lm = _num(get(f"RADIANCE_MULT_BAND_{idx}"))
        la = _num(get(f"RADIANCE_ADD_BAND_{idx}"))
        lmax = _num(get(f"L_MAX_BAND_{idx}"))
        lmin = _num(get(f"L_MIN_BAND_{idx}"))
        esun_mtl = _num(get(f"ESUN_BAND_{idx}", f"EARTH_SUN_RADIANCE_BAND_{idx}"))
        qmax = _num(get(f"QUANTIZE_CAL_MAX_BAND_{idx}"))
        qmin = _num(get(f"QUANTIZE_CAL_MIN_BAND_{idx}"))
        if rm is not None and ra is not None:
            calibration[band["name"]] = {
                "gain": rm,
                "offset": ra,
                "mode": "reflectance",
            }
        elif lm is not None and la is not None:
            calibration[band["name"]] = {
                "gain": lm,
                "offset": la,
                "mode": "radiance",
                "esun": esun_mtl or band.get("solar_irradiance"),
                "saturation_dn": qmax,
            }
        elif lmax is not None and lmin is not None and qmax is not None:
            gain = (lmax - lmin) / max(qmax - (qmin or 1), 1.0)
            calibration[band["name"]] = {
                "gain": gain,
                "offset": lmin - gain * (qmin or 1),
                "mode": "radiance",
                "esun": esun_mtl or band.get("solar_irradiance"),
                "saturation_dn": qmax,
            }
        elif band.get("solar_irradiance"):
            calibration[band["name"]] = {
                "gain": 1.0,
                "offset": 0.0,
                "mode": "radiance",
                "esun": esun_mtl or band["solar_irradiance"],
                "saturation_dn": qmax or cfg.get("saturation_dn"),
            }

    return {
        "format": "landsat_mtl",
        "sensor": sensor,
        "date": date,
        "time": time,
        "sza_deg": sza,
        "solar_azimuth_deg": solar_az,
        "earth_sun_distance": esd or 1.0,
        "product_level": get("PRODUCT_LEVEL", "L1"),
        "calibration": calibration,
        "scene_id": get("LANDSAT_SCENE_ID"),
    }


def parse_sentinel2_xml(text: str) -> dict:
    """Parse ESA Sentinel-2 L1C/L2A MTD_MSIL1C.xml metadata."""
    root = ET.fromstring(text)

    def tag_name(elem):
        return elem.tag.rsplit("}", 1)[-1]

    by_tag: dict[str, list[ET.Element]] = {}
    for elem in root.iter():
        by_tag.setdefault(tag_name(elem), []).append(elem)

    def first_text(tag, default=None):
        items = by_tag.get(tag, [])
        return items[0].text.strip() if items and items[0].text else default

    sza = _num(first_text("ZENITH_ANGLE", first_text("SUN_ZENITH_ANGLE")))
    az = _num(first_text("AZIMUTH_ANGLE", first_text("SUN_AZIMUTH_ANGLE")))
    quant = _num(first_text("QUANTIFICATION_VALUE"))
    offsets = {}
    for elem in by_tag.get("RADIO_ADD_OFFSET", []):
        bid = elem.attrib.get("band_id")
        if bid and elem.text:
            offsets[int(bid)] = float(elem.text.strip())
    sensing_time = first_text("SENSING_TIME", first_text("PRODUCT_START_TIME"))
    date = sensing_time[:10] if sensing_time else None
    product_level = first_text("PRODUCT_LEVEL", "L1C")

    cfg = load_sensor_config("sentinel2_msi")
    calibration = {}
    for i, band in enumerate(cfg["bands"], start=1):
        rad_off = offsets.get(i, 0.0)
        q = quant or cfg.get("quantification") or 10000.0
        calibration[band["name"]] = {
            "gain": 1.0 / q,
            "offset": -rad_off / q,
            "mode": "reflectance",
            "saturation_dn": cfg.get("saturation_dn"),
        }

    esd = 1.0
    if date:
        try:
            esd = earth_sun_distance_factor(
                dt.date.fromisoformat(date).timetuple().tm_yday
            )
        except ValueError:
            pass

    return {
        "format": "sentinel2_xml",
        "sensor": "sentinel2_msi",
        "date": date,
        "time": sensing_time,
        "sza_deg": sza,
        "solar_azimuth_deg": az,
        "earth_sun_distance": esd,
        "quantification": quant,
        "radiometric_offset_dn": offsets,
        "product_level": product_level,
        "calibration": calibration,
        "scene_id": first_text("PRODUCT_NAME"),
    }


def earth_sun_distance_factor(day_of_year: int) -> float:
    """Earth-sun distance in AU (Spencer / standard remote-sensing approximation)."""
    # Perihelion near Jan 4 (~0.9833 AU), aphelion near Jul 4 (~1.0167 AU)
    return 1.0 - 0.0167 * math.cos(2.0 * math.pi * (day_of_year - 4) / 365.0)


def estimate_sun_geometry(lat_deg: float, lon_deg: float, when_utc) -> dict:
    """Estimate solar zenith/azimuth and Earth-Sun distance from time and location.

    Uses the standard NOAA solar-position approximation (accuracy ~0.5 deg for
    sun zenith/azimuth), allowing the chain to run with reasonable geometry
    even when a scene has no MTL/XML/JSON metadata at all.
    ``when_utc`` may be a ``datetime`` (UTC or timezone-aware) or ISO string.
    """
    if isinstance(when_utc, str):
        text = when_utc.strip().replace("Z", "+00:00")
        try:
            when_utc = dt.datetime.fromisoformat(text)
        except ValueError:
            raise ValueError("Unrecognized sensing time: " + when_utc)
    if when_utc.tzinfo is not None:
        when_utc = when_utc.astimezone(dt.timezone.utc).replace(tzinfo=None)
    jd = (
        when_utc - dt.datetime(2000, 1, 1, 12, 0, 0)
    ).total_seconds() / 86400.0 + 2451545.0
    n = jd - 2451545.0
    mean_lon = (280.460 + 0.9856474 * n) % 360.0
    mean_anom = math.radians((357.528 + 0.9856003 * n) % 360.0)
    ecl_lon = math.radians(
        mean_lon + 1.915 * math.sin(mean_anom) + 0.020 * math.sin(2.0 * mean_anom)
    )
    obliq = math.radians(23.439 - 0.0000004 * n)
    decl = math.asin(math.sin(obliq) * math.sin(ecl_lon))
    eq_time = 4.0 * (
        mean_lon
        - math.degrees(
            math.atan2(math.cos(obliq) * math.sin(ecl_lon), math.cos(ecl_lon))
        )
    )
    eq_time = (eq_time + 180.0) % 360.0 - 180.0  # minutes

    utc_hours = (
        when_utc.hour
        + when_utc.minute / 60.0
        + when_utc.second / 3600.0
        + when_utc.microsecond / 3.6e9
    )
    true_solar_time = utc_hours + lon_deg / 15.0 + eq_time / 60.0
    hour_angle = math.radians((true_solar_time - 12.0) * 15.0)
    lat = math.radians(float(lat_deg))
    cos_sza = math.sin(lat) * math.sin(decl) + math.cos(lat) * math.cos(
        decl
    ) * math.cos(hour_angle)
    sza = math.degrees(math.acos(max(-1.0, min(1.0, cos_sza))))
    sin_sza = math.sin(math.radians(sza))
    cos_az = (math.sin(decl) - math.sin(lat) * cos_sza) / (
        math.cos(lat) * max(sin_sza, 1e-9)
    )
    az = math.degrees(math.acos(max(-1.0, min(1.0, cos_az))))
    if hour_angle > 0:
        az = 360.0 - az
    # Spencer 1971 Earth-Sun distance (AU)
    g = mean_anom
    esd = (
        1.00011
        + 0.034221 * math.cos(g)
        + 0.00128 * math.sin(g)
        + 0.000719 * math.cos(2 * g)
        + 0.000077 * math.sin(2 * g)
    )
    return {
        "sza_deg": round(sza, 4),
        "solar_azimuth_deg": round(az % 360.0, 4),
        "earth_sun_distance": round(esd, 6),
        "source": "solar_ephemeris",
    }


def normalize_scene_meta(meta: dict, sensor: str | None = None) -> dict:
    """Merge a parsed scene metadata dict with sensor defaults."""
    name = sensor or meta.get("sensor") or "sentinel2_msi"
    cfg = load_sensor_config(name)
    out = dict(meta)
    out["sensor"] = name
    out.setdefault("sza_deg", 30.0)
    out.setdefault("solar_azimuth_deg", 180.0)
    out.setdefault("vza_deg", 0.0)
    out.setdefault("rel_az_deg", 0.0)
    out.setdefault("earth_sun_distance", 1.0)
    out.setdefault("ozone_du", 300.0)
    out.setdefault("aerosol", "continental")
    out.setdefault("elevation_m", 0.0)
    out.setdefault("pixel_size_m", cfg.get("pixel_size_m", 30.0))
    out.setdefault("sensor_altitude_m", cfg.get("sensor_altitude_m", 705000.0))
    out["wavelengths_um"] = [
        float(b["wavelength_um"]) for b in cfg["bands"] if not b.get("is_pan", False)
    ]
    return out


def save_scene_meta(meta: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2, ensure_ascii=False, sort_keys=True)


def load_scene_meta(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------------------
# 2. Radiometric calibration
# ---------------------------------------------------------------------------


def dn_to_radiance(dn: np.ndarray, gain=1.0, offset=0.0) -> np.ndarray:
    """Linear radiometric calibration L = gain * DN + offset."""
    return np.asarray(dn, dtype=np.float64) * gain + offset


def radiance_to_toa_reflectance(
    radiance: np.ndarray,
    esun: float,
    sza_deg: float,
    earth_sun_distance: float = 1.0,
) -> np.ndarray:
    """Convert spectral radiance to TOA reflectance: pi * L * d^2 / (ESUN * cos(sza))."""
    cos_sza = max(math.cos(math.radians(sza_deg)), 0.05)
    return math.pi * radiance * (earth_sun_distance**2) / (float(esun) * cos_sza)


def _as_band_param(value, nb: int, name: str) -> np.ndarray:
    if value is None:
        return np.ones(nb, dtype=np.float64)
    arr = np.asarray(value, dtype=np.float64)
    if arr.ndim == 0:
        return np.full(nb, float(arr))
    if arr.size != nb:
        raise ValueError("{} must be scalar or length {}".format(name, nb))
    return arr.ravel().astype(np.float64)


def calibrate_bands(
    dn: np.ndarray,
    gains=1.0,
    offsets=0.0,
    esun=None,
    sza_deg: float | None = None,
    earth_sun_distance: float = 1.0,
    quantification: float | None = None,
    saturation_dn: float | None = None,
    radiometric_offset: float = 0.0,
    output: str = "reflectance",
) -> tuple[np.ndarray, np.ndarray]:
    """Calibrate a (H, W, B) DN cube to TOA reflectance or radiance.

    Returns (calibrated_cube, saturated_mask). Invalid input pixels keep NODATA.
    Quantification (e.g. 10000 for Sentinel-2 L1C) takes precedence over
    ESUN-based conversion because L1C products already encode reflectance.
    """
    arr = np.asarray(dn, dtype=np.float64)
    if arr.ndim == 2:
        arr = arr[..., None]
    h, w, nb = arr.shape
    g = _as_band_param(gains, nb, "gains")
    o = _as_band_param(offsets, nb, "offsets")
    e = (
        _as_band_param(esun, nb, "esun")
        if esun is not None
        else np.zeros(nb, dtype=np.float64)
    )
    q = (
        _as_band_param(quantification, nb, "quantification")
        if quantification is not None
        else np.zeros(nb, dtype=np.float64)
    )

    valid = _valid3d(arr)
    dn_clean = np.where(valid, arr, 0.0)
    sat = np.zeros((h, w), dtype=bool)
    if saturation_dn is not None:
        sat = np.any((dn >= float(saturation_dn)) & valid, axis=-1)
    sat = sat | np.any(dn_clean < 0, axis=-1)

    radiance = g * (dn_clean - float(radiometric_offset)) + o  # (H,W,B)
    if output == "radiance":
        if np.any(q > 0) and np.any(e > 0) and sza_deg is not None:
            # DN -> reflectance -> radiance for quantified L1C products
            rho = radiance / q
            cos_sza = max(math.cos(math.radians(sza_deg)), 0.05)
            radiance = rho * e * cos_sza / (math.pi * earth_sun_distance**2)
        out = radiance
    else:
        if np.any(q > 0):
            out = radiance / q
        elif np.any(e > 0) and sza_deg is not None:
            cos_sza = max(math.cos(math.radians(sza_deg)), 0.05)
            out = math.pi * radiance * (earth_sun_distance**2) / (e * cos_sza)
        else:
            out = radiance
    out = np.where(valid & (~sat)[..., None], out, NODATA)
    return out.astype(np.float32), sat


# ---------------------------------------------------------------------------
# 3. Cloud / shadow / snow / water masking
# ---------------------------------------------------------------------------


def _band(
    toa: np.ndarray, wavelengths: Sequence[float], target: float, tol: float = 0.10
) -> np.ndarray | None:
    try:
        idx = nearest_band(np.asarray(wavelengths), target, tol)
    except (ValueError, IndexError):
        return None
    if idx is None:
        return None
    return toa[..., idx].astype(np.float64)


def _ratio(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    denom = a + b
    return np.divide(a - b, denom, out=np.zeros_like(denom), where=np.abs(denom) > 1e-6)


def water_mask(toa: np.ndarray, wavelengths: Sequence[float]) -> np.ndarray:
    """NDWI-based open-water mask (green 0.56 um, NIR 0.84 um)."""
    green = _band(toa, wavelengths, 0.56)
    nir = _band(toa, wavelengths, 0.84)
    if green is None or nir is None:
        return np.zeros(toa.shape[:2], dtype=bool)
    ndwi = _ratio(green, nir)
    return (ndwi > 0.05) & (nir < 0.22)


def snow_mask(
    toa: np.ndarray, wavelengths: Sequence[float], ndsi_thr: float = 0.40
) -> np.ndarray:
    """NDSI-based snow/ice mask (green 0.56 um, SWIR1 1.61 um, NIR > 0.11)."""
    green = _band(toa, wavelengths, 0.56)
    swir1 = _band(toa, wavelengths, 1.61)
    nir = _band(toa, wavelengths, 0.84)
    if green is None or swir1 is None or nir is None:
        return np.zeros(toa.shape[:2], dtype=bool)
    ndsi = _ratio(green, swir1)
    return (ndsi > ndsi_thr) & (nir > 0.11)


def cloud_mask_spectral(
    toa: np.ndarray,
    wavelengths: Sequence[float],
    brightness_thr: float = 0.28,
    whiteness_thr: float = 0.22,
    cirrus_thr: float = 0.012,
    blue_thr: float = 0.22,
) -> np.ndarray:
    """Optical cloud + cirrus detection using brightness, whiteness and 1.38 um."""
    valid = valid_mask(toa)
    vis = [i for i, wl in enumerate(wavelengths) if 0.42 <= wl <= 1.30]
    if vis:
        sub = toa[..., vis].astype(np.float64)
        mean = np.mean(sub, axis=-1)
        spread = np.max(sub, axis=-1) - np.min(sub, axis=-1)
        whiteness = np.divide(spread, mean, out=np.ones_like(mean), where=mean > 1e-4)
    else:
        mean = np.mean(toa.astype(np.float64), axis=-1)
        whiteness = np.ones_like(mean)
    blue = _band(toa, wavelengths, 0.47)
    cloud = (mean > brightness_thr) & (whiteness < whiteness_thr)
    if blue is not None:
        cloud |= (blue > blue_thr) & (whiteness < whiteness_thr * 1.4)
    cirrus = _band(toa, wavelengths, 1.375, tol=0.06)
    thin_cirrus = np.zeros(toa.shape[:2], dtype=bool)
    if cirrus is not None:
        thin_cirrus = cirrus > cirrus_thr
    snow = snow_mask(toa, wavelengths)
    return valid & ((cloud & (~snow)) | thin_cirrus)


def shadow_shift_mask(
    cloud: np.ndarray,
    sza_deg: float,
    solar_azimuth_deg: float,
    cloud_height_m: float = 8000.0,
    pixel_size_m: float = 30.0,
    dark_nir: np.ndarray | None = None,
    dark_thr: float = 0.16,
    dilate_px: int = 1,
) -> np.ndarray:
    """Cast cloud shadow along the solar azimuth and optionally require darkness.

    Sun azimuth is clockwise from North. Rows increase southward, columns
    increase eastward, so a cloud shadow shifts by
        dy = +H * tan(sza) * cos(az) / pixel_size
        dx = -H * tan(sza) * sin(az) / pixel_size
    """
    theta = math.radians(sza_deg)
    az = math.radians(solar_azimuth_deg)
    length = float(cloud_height_m) * math.tan(theta) / max(float(pixel_size_m), 1e-3)
    dy = length * math.cos(az)
    dx = -length * math.sin(az)
    shifted = (
        ndimage.shift(
            cloud.astype(np.float32), (dy, dx), order=0, mode="constant", cval=0.0
        )
        > 0.5
    )
    if dilate_px > 0:
        shifted = ndimage.binary_dilation(shifted, iterations=int(dilate_px))
    if dark_nir is not None:
        shifted &= dark_nir < dark_thr
    return shifted


def classify_qa(
    toa: np.ndarray,
    wavelengths: Sequence[float],
    sza_deg: float = 30.0,
    solar_azimuth_deg: float = 180.0,
    cloud_height_m: float = 8000.0,
    pixel_size_m: float = 30.0,
    qa_band: np.ndarray | None = None,
    qa_type: str = "none",
    brightness_thr: float = 0.28,
    whiteness_thr: float = 0.22,
    cirrus_thr: float = 0.012,
    *,
    cloud_height_dark_check: bool = True,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return (qa_code_map, cloud, shadow, snow) for a TOA reflectance cube.

    QA codes: 0 clear, 1 water, 2 cloud shadow, 3 snow/ice, 4 thin cirrus,
    5 cloud, 6 saturated. Invalid pixels are NODATA.
    qa_type = 'scl' (Sentinel-2 Scene Classification Layer) or 'cfmask'
    (Landsat BQA bit flags: bit3 cloud, bit4 shadow, bit5 snow) overrides the
    spectral tests where the auxiliary QA band is valid.
    """
    valid = valid_mask(toa)
    shape = toa.shape[:2]
    cloud_all = cloud_mask_spectral(
        toa,
        wavelengths,
        brightness_thr=brightness_thr,
        whiteness_thr=whiteness_thr,
        cirrus_thr=cirrus_thr,
    )
    snow = snow_mask(toa, wavelengths)
    water = water_mask(toa, wavelengths)
    cirrus_band = _band(toa, wavelengths, 1.375, tol=0.06)
    thin_cirrus = (
        (cirrus_band > cirrus_thr) & (cirrus_band < 0.06)
        if cirrus_band is not None
        else np.zeros(shape, bool)
    )
    # Separate thin cirrus from opaque cloud so QA code 4 is not overwritten
    cloud = cloud_all & (~thin_cirrus) & (~snow)

    if qa_band is not None and qa_type.lower() != "none":
        q = np.asarray(qa_band, dtype=np.float64)
        qok = valid_mask(q[..., None] if q.ndim == 2 else q)
        if qa_type.lower() == "scl":
            qi = np.rint(q).astype(int)
            cloud = np.where(qok, np.isin(qi, [8, 9]), cloud)
            thin_cirrus = np.where(qok, qi == 10, thin_cirrus)
            snow = np.where(qok, qi == 11, snow)
            water = np.where(qok, qi == 6, water)
            aux_shadow = np.where(qok, qi == 3, False)
        elif qa_type.lower() == "cfmask":
            qi = np.rint(q).astype(np.int64)
            cloud = np.where(qok, (qi & 0x08) != 0, cloud)
            aux_shadow = np.where(qok, (qi & 0x10) != 0, False)
            snow = np.where(qok, (qi & 0x20) != 0, snow)
        else:
            raise ValueError("qa_type must be none, scl or cfmask")
        cloud = valid & cloud & (~snow) & (~thin_cirrus)
        snow = valid & snow
    else:
        aux_shadow = None

    nir = _band(toa, wavelengths, 0.84)
    if cloud_height_dark_check and nir is not None:
        shadow = shadow_shift_mask(
            cloud,
            sza_deg,
            solar_azimuth_deg,
            cloud_height_m,
            pixel_size_m,
            dark_nir=nir,
        )
    else:
        shadow = shadow_shift_mask(
            cloud,
            sza_deg,
            solar_azimuth_deg,
            cloud_height_m,
            pixel_size_m,
        )
    if aux_shadow is not None:
        shadow = shadow | aux_shadow
    shadow &= valid & (~cloud) & (~snow) & (~water)

    qa = np.zeros(shape, dtype=np.float32)
    qa[water] = QA_CODES["water"]
    qa[shadow] = QA_CODES["shadow"]
    qa[snow] = QA_CODES["snow"]
    qa[thin_cirrus] = QA_CODES["cirrus"]
    qa[cloud] = QA_CODES["cloud"]
    qa[~valid] = NODATA
    return qa, cloud, shadow, snow


# ---------------------------------------------------------------------------
# 4. Geometric correction
# ---------------------------------------------------------------------------


def estimate_shift(
    ref: np.ndarray, mov: np.ndarray, max_shift: int | None = None
) -> tuple[float, float]:
    """Estimate the (dy, dx) shift to apply to mov so it aligns with ref.

    Uses Fourier phase correlation with a Hann window and parabolic peak
    refinement for sub-pixel accuracy.
    """
    a = np.asarray(ref, dtype=np.float64)
    b = np.asarray(mov, dtype=np.float64)
    if a.shape != b.shape:
        raise ValueError("ref and mov must have the same shape")
    a = np.nan_to_num(a, nan=0.0, posinf=0.0, neginf=0.0)
    b = np.nan_to_num(b, nan=0.0, posinf=0.0, neginf=0.0)
    a[a <= -9000] = 0.0
    b[b <= -9000] = 0.0
    win = np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1]))
    fa = np.fft.fft2(a * win)
    fb = np.fft.fft2(b * win)
    cross = fa * np.conj(fb)
    denom = np.abs(cross)
    cross = np.divide(cross, denom, out=np.zeros_like(cross), where=denom > 1e-12)
    corr = np.fft.ifft2(cross).real
    py, px = np.unravel_index(np.argmax(corr), corr.shape)
    h, w = corr.shape

    def refine(c, p, n):
        if p == 0 or p == n - 1:
            return float(p)
        y0, y1, y2 = c[p - 1], c[p], c[p + 1]
        denom = y0 - 2 * y1 + y2
        return float(p + 0.5 * (y0 - y2) / denom) if abs(denom) > 1e-12 else float(p)

    dy = refine(corr[:, px], py, h)
    dx = refine(corr[py, :], px, w)
    if dy > h / 2:
        dy -= h
    if dx > w / 2:
        dx -= w
    if max_shift is not None:
        dy = float(np.clip(dy, -max_shift, max_shift))
        dx = float(np.clip(dx, -max_shift, max_shift))
    # With ifft2(F_ref * conj(F_mov)) the correlation peak is at (-d, -e)
    # when mov(y,x) = ref(y-d, x-e), which is exactly the ndimage.shift
    # offset needed to align mov onto ref.
    return dy, dx


def _poly_terms(r: np.ndarray, c: np.ndarray, order: int) -> np.ndarray:
    cols = []
    for total in range(order + 1):
        for i in range(total + 1):
            j = total - i
            cols.append((r**i) * (c**j))
    return np.stack(cols, axis=-1)


def fit_polynomial(
    dst_pts: np.ndarray, src_pts: np.ndarray, order: int = 1
) -> tuple[np.ndarray, float]:
    """Fit a polynomial mapping destination (row, col) -> source (row, col).

    Returns (coefficients, rmse_pixels). For order=1 use >=3 GCPs, order=2 >=6.
    """
    dst = np.asarray(dst_pts, dtype=np.float64)
    src = np.asarray(src_pts, dtype=np.float64)
    if dst.shape != src.shape or dst.ndim != 2 or dst.shape[1] != 2:
        raise ValueError("dst_pts and src_pts must be (N, 2) arrays")
    min_gcp = {1: 3, 2: 6, 3: 10}.get(order, order + 2)
    if len(dst) < min_gcp:
        raise ValueError("order {} needs at least {} GCPs".format(order, min_gcp))
    A = _poly_terms(dst[:, 0], dst[:, 1], order)
    coeff_row, _, _, _ = np.linalg.lstsq(A, src[:, 0], rcond=None)
    coeff_col, _, _, _ = np.linalg.lstsq(A, src[:, 1], rcond=None)
    pred_r = A @ coeff_row
    pred_c = A @ coeff_col
    rmse = float(
        np.sqrt(np.mean((pred_r - src[:, 0]) ** 2 + (pred_c - src[:, 1]) ** 2))
    )
    return np.stack([coeff_row, coeff_col], axis=-1), rmse


def evaluate_polynomial(
    rows: np.ndarray, cols: np.ndarray, coeffs: np.ndarray, order: int
) -> tuple[np.ndarray, np.ndarray]:
    A = _poly_terms(rows, cols, order)
    return A @ coeffs[:, 0], A @ coeffs[:, 1]


def warp_polynomial(
    data: np.ndarray,
    coeffs: np.ndarray,
    order: int = 1,
    output_shape: tuple[int, int] | None = None,
    resample: str = "bilinear",
) -> np.ndarray:
    """Resample (H, W[, B]) data using a destination->source polynomial."""
    arr = np.asarray(data, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr[..., None]
    h, w, nb = arr.shape
    oh, ow = output_shape or (h, w)
    rr, cc = np.meshgrid(
        np.arange(oh, dtype=np.float64), np.arange(ow, dtype=np.float64), indexing="ij"
    )
    sr, sc = evaluate_polynomial(rr, cc, coeffs, order)
    order_interp = {"nearest": 0, "bilinear": 1, "cubic": 3}.get(resample, 1)
    out = np.empty((oh, ow, nb), dtype=np.float32)
    for b in range(nb):
        src_band = np.where(arr[..., b] <= -9000, np.nan, arr[..., b]).astype(
            np.float64
        )
        warped = ndimage.map_coordinates(
            np.nan_to_num(src_band, nan=0.0),
            [sr, sc],
            order=order_interp,
            mode="constant",
            cval=0.0,
            prefilter=order_interp > 1,
        )
        if order_interp > 0:
            valid_w = (
                ndimage.map_coordinates(
                    np.isfinite(src_band).astype(np.float32),
                    [sr, sc],
                    order=0,
                    mode="constant",
                    cval=0.0,
                )
                > 0.5
            )
            warped = np.where(valid_w, warped, np.nan)
        out[..., b] = np.where(np.isfinite(warped), warped, NODATA)
    return out[..., 0] if nb == 1 else out


def parse_rpc(text: str) -> dict:
    """Parse a GDAL/NGA RPC00B text file or a JSON RPC definition."""
    stripped = text.strip()
    if stripped.startswith("{"):
        return json.loads(stripped)
    flat = {}
    for line in stripped.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            flat[k.strip().upper()] = float(v.strip())
    rpc = {
        k: flat[k]
        for k in (
            "LONG_OFF",
            "LONG_SCALE",
            "LAT_OFF",
            "LAT_SCALE",
            "HEIGHT_OFF",
            "HEIGHT_SCALE",
            "LINE_OFF",
            "LINE_SCALE",
            "SAMP_OFF",
            "SAMP_SCALE",
        )
        if k in flat
    }
    for prefix in (
        "LINE_NUM_COEFF",
        "LINE_DEN_COEFF",
        "SAMP_NUM_COEFF",
        "SAMP_DEN_COEFF",
    ):
        rpc[prefix] = [flat["{}_{}".format(prefix, i)] for i in range(1, 21)]
    return rpc


def _rpc_monomials(x: np.ndarray, y: np.ndarray, z: np.ndarray) -> np.ndarray:
    return np.stack([(x**i) * (y**j) * (z**k) for i, j, k in RPC_TERMS], axis=-1)


def rpc_evaluate(
    lon: np.ndarray, lat: np.ndarray, height: np.ndarray, rpc: dict, kind: str = "line"
) -> np.ndarray:
    """Evaluate RPC00B polynomial ratio for image line or sample coordinate."""
    prefix = "LINE" if kind.lower() == "line" else "SAMP"
    x = (np.asarray(lon, np.float64) - rpc["LONG_OFF"]) / rpc["LONG_SCALE"]
    y = (np.asarray(lat, np.float64) - rpc["LAT_OFF"]) / rpc["LAT_SCALE"]
    z = (np.asarray(height, np.float64) - rpc["HEIGHT_OFF"]) / rpc["HEIGHT_SCALE"]
    m = _rpc_monomials(x, y, z)
    num = m @ np.asarray(rpc[prefix + "_NUM_COEFF"], np.float64)
    den = m @ np.asarray(rpc[prefix + "_DEN_COEFF"], np.float64)
    return rpc[prefix + "_OFF"] + rpc[prefix + "_SCALE"] * (num / den)


def rpc_orthorectify(
    bands: np.ndarray,
    rpc: dict,
    lon: np.ndarray,
    lat: np.ndarray,
    height: np.ndarray,
    resample: str = "bilinear",
) -> np.ndarray:
    """Orthorectify optical bands onto a ground (lon, lat, elevation) grid via RPC."""
    arr = np.asarray(bands, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr[..., None]
    lon2, lat2 = np.broadcast_arrays(
        np.asarray(lon, np.float64), np.asarray(lat, np.float64)
    )
    h2 = np.broadcast_to(np.asarray(height, np.float64), lon2.shape)
    line = rpc_evaluate(lon2, lat2, h2, rpc, "line")
    samp = rpc_evaluate(lon2, lat2, h2, rpc, "sample")
    order_interp = {"nearest": 0, "bilinear": 1, "cubic": 3}.get(resample, 1)
    h, w, nb = arr.shape
    out = np.empty((*lon2.shape, nb), dtype=np.float32)
    for b in range(nb):
        src = np.where(arr[..., b] <= -9000, np.nan, arr[..., b]).astype(np.float64)
        res = ndimage.map_coordinates(
            np.nan_to_num(src, nan=0.0),
            [line, samp],
            order=order_interp,
            mode="constant",
            cval=0.0,
            prefilter=order_interp > 1,
        )
        if order_interp > 0:
            ok = (
                ndimage.map_coordinates(
                    np.isfinite(src).astype(np.float32),
                    [line, samp],
                    order=0,
                    mode="constant",
                    cval=0.0,
                )
                > 0.5
            )
            res = np.where(ok, res, np.nan)
        valid_geo = (line >= 0) & (line < h - 1) & (samp >= 0) & (samp < w - 1)
        out[..., b] = np.where(valid_geo & np.isfinite(res), res, NODATA)
    return out[..., 0] if nb == 1 else out


def bowtie_correct(
    data: np.ndarray,
    scan_length: int = 270,
    overlap_pixels: int = 10,
) -> np.ndarray:
    """Remove cross-track scanner bowtie by angle-weighted overlap averaging.

    MODIS-class whisk-broom scanners image ground positions near swath edges in
    two adjacent scans at different scan angles. For each overlapping along-track
    row, the two observations are blended with weights increasing toward nadir
    (smaller scan angle). Input is a (H, W[, B]) TOA/DN cube.
    """
    arr = np.asarray(data, dtype=np.float64)
    is_2d = arr.ndim == 2
    if is_2d:
        arr = arr[..., None]
    h, w, nb = arr.shape
    stride = max(int(scan_length) - int(overlap_pixels), 1)
    ov = min(int(overlap_pixels), stride)
    out = arr.copy()
    valid = _valid3d(arr)
    count = np.where(valid, 1.0, 0.0)
    start = stride
    while start + ov <= h:
        for r in range(ov):
            row_curr = start + r
            row_prev = start - stride + r
            if row_curr >= h or row_prev < 0:
                continue
            alpha = (r + 1.0) / (ov + 1.0)  # larger for the scan closer to nadir
            v_curr = valid[row_curr]
            v_prev = valid[row_prev]
            denom = np.where(v_curr, alpha, 0.0) + np.where(v_prev, 1.0 - alpha, 0.0)
            blended = np.zeros((w, nb), dtype=np.float64)
            for b in range(nb):
                vc = v_curr[..., b]
                vp = v_prev[..., b]
                num = np.where(vc, alpha * arr[row_curr, :, b], 0.0)
                num += np.where(vp, (1.0 - alpha) * arr[row_prev, :, b], 0.0)
                blended[:, b] = np.divide(
                    num, denom[..., b], out=np.full(w, NODATA), where=denom[..., b] > 0
                )
            out[row_curr] = np.where(denom > 0, blended, out[row_curr])
            count[row_curr] += 1.0
        start += stride
    out = np.where(_valid3d(out), out, NODATA)
    return out[..., 0].astype(np.float32) if is_2d else out.astype(np.float32)


def resample_to_shape(
    data: np.ndarray, shape: tuple[int, int], resample: str = "bilinear"
) -> np.ndarray:
    """Resample a (H, W[, B]) array to an exact (rows, cols) target shape."""
    arr = np.asarray(data, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr[..., None]
    oh, ow = shape
    h, w, nb = arr.shape
    rr = (np.arange(oh, dtype=np.float64) + 0.5) * h / oh - 0.5
    cc = (np.arange(ow, dtype=np.float64) + 0.5) * w / ow - 0.5
    r2, c2 = np.meshgrid(rr, cc, indexing="ij")
    order_interp = {"nearest": 0, "bilinear": 1, "cubic": 3}.get(resample, 1)
    out = np.empty((oh, ow, nb), dtype=np.float32)
    for b in range(nb):
        src = np.where(arr[..., b] <= -9000, np.nan, arr[..., b]).astype(np.float64)
        res = ndimage.map_coordinates(
            np.nan_to_num(src, nan=0.0),
            [r2, c2],
            order=order_interp,
            mode="nearest",
            prefilter=order_interp > 1,
        )
        out[..., b] = np.where(np.isfinite(res), res, NODATA)
    return out[..., 0] if nb == 1 else out


# ---------------------------------------------------------------------------
# 5. Topographic correction
# ---------------------------------------------------------------------------


def dem_gradient(
    dem: np.ndarray, pixel_size_m: float = 30.0
) -> tuple[np.ndarray, np.ndarray]:
    """Compute terrain slope (radians) and aspect (radians clockwise from North)
    using the Horn 3x3 finite-difference kernel.
    """
    z = np.asarray(dem, dtype=np.float64)
    z = np.where(np.isfinite(z) & (z > -9000), z, np.nan)
    zf = np.nan_to_num(z, nan=0.0)
    dz_dx = (
        (zf[:-2, 2:] + 2 * zf[1:-1, 2:] + zf[2:, 2:])
        - (zf[:-2, :-2] + 2 * zf[1:-1, :-2] + zf[2:, :-2])
    ) / (8.0 * pixel_size_m)
    dz_dy = (
        (zf[2:, :-2] + 2 * zf[2:, 1:-1] + zf[2:, 2:])
        - (zf[:-2, :-2] + 2 * zf[:-2, 1:-1] + zf[:-2, 2:])
    ) / (8.0 * pixel_size_m)
    # rows increase southward, so northward gradient is -dz_dy
    gx = np.zeros_like(z)
    gy = np.zeros_like(z)
    gx[1:-1, 1:-1] = dz_dx
    gy[1:-1, 1:-1] = -dz_dy
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(gx, gy) % (2.0 * math.pi)  # 0 = North, clockwise
    return slope, aspect


def local_incidence(
    slope: np.ndarray, aspect: np.ndarray, sza_deg: float, solar_azimuth_deg: float
) -> np.ndarray:
    """Cosine of the local solar incidence angle on sloped terrain."""
    sza = math.radians(sza_deg)
    sa = math.radians(solar_azimuth_deg)
    return np.cos(slope) * math.cos(sza) + np.sin(slope) * math.sin(sza) * np.cos(
        aspect - sa
    )


def topographic_correct(
    rho: np.ndarray,
    dem: np.ndarray,
    pixel_size_m: float = 30.0,
    sza_deg: float = 30.0,
    solar_azimuth_deg: float = 180.0,
    method: str = "c",
    c_factor: float | None = None,
    minnaert_k: float = 1.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Slope/aspect illumination normalization of surface reflectance.

    Methods: 'c' (C-correction), 'scc' (Sun-Canopy-Sensor + C),
    'cos' (cosine), 'minnaert'. Returns (corrected_cube, cos_incidence).
    """
    arr = np.asarray(rho, dtype=np.float64)
    if arr.ndim == 2:
        arr = arr[..., None]
    valid = valid_mask(arr) & np.isfinite(dem) & (dem > -9000)
    slope, aspect = dem_gradient(dem, pixel_size_m)
    cos_i = local_incidence(slope, aspect, sza_deg, solar_azimuth_deg)
    cos_i = np.where(valid, cos_i, np.nan)
    cos_sza = max(math.cos(math.radians(sza_deg)), 0.05)
    safe_i = np.clip(cos_i, 0.05, None)

    if method in ("c", "scc"):
        if c_factor is not None:
            c = float(c_factor)
        else:
            numerator = np.nansum(np.where(valid[..., None], arr, 0.0), axis=(0, 1))
            denom = np.nansum(
                np.where(valid[..., None], arr * safe_i[..., None], 0.0), axis=(0, 1)
            )
            c_arr = np.divide(
                numerator,
                np.maximum(denom - numerator, 1e-4),
                out=np.full_like(numerator, 0.1),
                where=(denom - numerator) > 1e-4,
            )
            c = float(np.clip(np.nanmedian(c_arr), 0.01, 2.0))
        if method == "c":
            factor = (cos_sza + c) / (safe_i + c)
        else:
            factor = (np.cos(slope) * cos_sza + c) / (safe_i + c)
    elif method == "cos":
        factor = cos_sza / safe_i
    elif method == "minnaert":
        factor = (cos_sza / safe_i) ** float(minnaert_k)
    else:
        raise ValueError("method must be c, scc, cos or minnaert")

    corrected = np.where(valid[..., None], arr * factor[..., None], NODATA)
    corrected = np.clip(corrected, 0.0, 1.5)
    return corrected.astype(np.float32), cos_i.astype(np.float32)


# ---------------------------------------------------------------------------
# 6. Cropping, colour balancing and mosaicking
# ---------------------------------------------------------------------------


def crop_bands(
    data: np.ndarray,
    rows: tuple[int, int] | None = None,
    cols: tuple[int, int] | None = None,
) -> np.ndarray:
    r0, r1 = rows if rows else (0, data.shape[0])
    c0, c1 = cols if cols else (0, data.shape[1])
    return np.asarray(data)[r0:r1, c0:c1, ...].copy()


def histogram_match(
    src: np.ndarray, ref: np.ndarray, clip_pct: float = 2.0
) -> np.ndarray:
    """Per-band percentile linear colour matching of src to ref."""
    a = np.asarray(src, dtype=np.float64)
    b = np.asarray(ref, dtype=np.float64)
    if a.ndim == 2:
        a = a[..., None]
    if b.ndim == 2:
        b = b[..., None]
    out = a.copy()
    for band in range(min(a.shape[-1], b.shape[-1])):
        sa = a[..., band][(a[..., band] > -9000) & np.isfinite(a[..., band])]
        sb = b[..., band][(b[..., band] > -9000) & np.isfinite(b[..., band])]
        if sa.size < 10 or sb.size < 10:
            continue
        lo_a, hi_a = np.percentile(sa, [clip_pct, 100 - clip_pct])
        lo_b, hi_b = np.percentile(sb, [clip_pct, 100 - clip_pct])
        scale = (hi_b - lo_b) / max(hi_a - lo_a, 1e-6)
        mapped = (a[..., band] - lo_a) * scale + lo_b
        out[..., band] = np.clip(mapped, 0.0, 1.5)
    out[a <= -9000] = NODATA
    return out.astype(np.float32)


def _seamline_weight(
    scene_a: np.ndarray, scene_b: np.ndarray, feather_px: int
) -> np.ndarray:
    """Weight (0..1) favouring scene_a in the overlap of two scenes.

    A minimum-gradient cut is found with Dijkstra's algorithm on the overlap
    of scene_a, then feathered across +/- feather_px rows around the cut.
    Outside the overlap the returned weight is 1 where scene_a is valid.
    """
    va = valid_mask(scene_a)
    vb = valid_mask(scene_b)
    overlap = va & vb
    h, w = overlap.shape
    weight = va.astype(np.float64)
    if not overlap.any():
        return weight
    f = max(float(feather_px), 1.0)
    va3 = va[..., None] if np.ndim(scene_a) == 3 else va
    lum = np.mean(np.where(va3, scene_a, 0.0), axis=-1)
    gy, gx = np.gradient(lum)
    cost = np.clip(np.hypot(gx, gy), 0.01, 1.0)
    idx = -np.ones((h, w), dtype=np.int64)
    pts = np.argwhere(overlap)
    idx[pts[:, 0], pts[:, 1]] = np.arange(len(pts))
    n = len(pts)
    rows, cols, data = [], [], []
    for k, (r, c) in enumerate(pts):
        for dr, dc in ((0, 1), (1, 0)):
            rr, cc = r + dr, c + dc
            if 0 <= rr < h and 0 <= cc < w and idx[rr, cc] >= 0:
                j = int(idx[rr, cc])
                edge = float(cost[r, c] + cost[rr, cc])
                rows.extend([k, j])
                cols.extend([j, k])
                data.extend([edge, edge])
    graph = csr_matrix((data, (rows, cols)), shape=(n, n))
    min_row, max_row = int(pts[:, 0].min()), int(pts[:, 0].max())
    starts = np.unique(idx[min_row, :])
    starts = starts[starts >= 0]
    goals = np.unique(idx[max_row, :])
    goals = goals[goals >= 0]
    if starts.size == 0 or goals.size == 0:
        return np.where(vb, 0.5, weight)
    dist, pred = dijkstra(
        graph, directed=False, indices=starts, return_predecessors=True
    )
    best_si, best_gi = 0, -1
    best_cost = float("inf")
    for si in range(len(starts)):
        gi = int(goals[int(np.argmin(dist[si, goals]))])
        if dist[si, gi] < best_cost:
            best_cost, best_si, best_gi = float(dist[si, gi]), si, gi
    path = []
    node = best_gi
    while node >= 0 and node != int(starts[best_si]) and len(path) < n:
        path.append(node)
        node = int(pred[best_si, node])
    path.append(int(starts[best_si]))
    seam = np.zeros((h, w), dtype=bool)
    coords = pts[path]
    seam[coords[:, 0], coords[:, 1]] = True
    # One representative seam row per column (assumes along-track adjacency)
    cols_present, mean_rows = np.unique(coords[:, 1], return_inverse=True)
    seam_row = np.zeros(w, dtype=np.float64)
    sums = np.bincount(mean_rows, weights=coords[:, 0])
    counts = np.bincount(mean_rows)
    seam_row[cols_present] = sums / np.maximum(counts, 1)
    valid_cols = cols_present
    if valid_cols.size >= 2:
        seam_row = np.interp(np.arange(w), valid_cols, seam_row[valid_cols])
    else:
        seam_row[:] = float(np.mean(coords[:, 0]))
    rr = np.arange(h, dtype=np.float64)[:, None]
    signed = (rr - seam_row[None, :]) / f
    w_a = np.clip(0.5 - signed, 0.0, 1.0)
    w_a = ndimage.gaussian_filter(w_a, sigma=max(f / 4.0, 0.5))
    return np.where(overlap, w_a, weight)


def mosaic_bands(
    scenes: Sequence[np.ndarray],
    method: str = "feather",
    feather_px: int = 16,
    *,
    color_balance: bool = False,
) -> np.ndarray:
    """Blend co-registered scenes on a common grid into one multi-band cube.

    Scenes carry NODATA where they have no coverage. 'feather' blends by
    distance-to-edge weights, 'average' takes the arithmetic mean of valid
    observations, 'seamline' finds a minimum-gradient cut in each overlap and
    feathers across it.
    """
    if not scenes:
        raise ValueError("No scenes provided")
    arrays = []
    for s in scenes:
        a = np.asarray(s, dtype=np.float64)
        arrays.append(a[..., None] if a.ndim == 2 else a)
    nb = max(a.shape[-1] for a in arrays)
    ref = arrays[0]
    if color_balance:
        arrays = [histogram_match(a, ref) if i > 0 else a for i, a in enumerate(arrays)]
    h, w = arrays[0].shape[:2]
    if method == "seamline":
        acc = np.where(_valid3d(arrays[0]), arrays[0], 0.0)[..., :nb].copy()
        acc_valid = valid_mask(arrays[0])
        for i in range(1, len(arrays)):
            a = arrays[i]
            va = _valid3d(a)
            va2 = np.all(va, axis=-1)
            w_a = _seamline_weight(
                np.where(acc_valid[..., None], acc, NODATA), a, feather_px
            )
            both = (~acc_valid) & va2
            w_a = np.where(both, 1.0, w_a)
            wa3 = w_a[..., None]
            both_px = acc_valid & va2
            acc = np.where(
                both_px[..., None],
                acc * wa3 + a * (1.0 - wa3),
                np.where(va, a, acc),
            )
            acc_valid = acc_valid | va2
        result = np.where(acc_valid[..., None], acc, NODATA).astype(np.float32)
        return result[..., 0] if nb == 1 else result

    acc = np.zeros((h, w, nb), dtype=np.float64)
    wsum = np.zeros((h, w), dtype=np.float64)
    for a in arrays:
        valid = _valid3d(a)
        if method == "feather":
            d = ndimage.distance_transform_edt(np.all(valid, axis=-1)).astype(
                np.float64
            )
            weight = np.minimum(d, max(float(feather_px), 1.0)) + 0.01
            weight = np.where(np.all(valid, axis=-1), weight, 0.0)
        elif method == "average":
            weight = np.all(valid, axis=-1).astype(np.float64)
        else:
            raise ValueError("method must be feather, average or seamline")
        acc[..., : a.shape[-1]] += np.where(valid, a, 0.0) * weight[..., None]
        wsum += weight
    out = np.divide(
        acc, wsum[..., None], out=np.full_like(acc, NODATA), where=wsum[..., None] > 0
    )
    return out.astype(np.float32)[..., 0] if nb == 1 else out.astype(np.float32)


# ---------------------------------------------------------------------------
# 7. Pansharpening
# ---------------------------------------------------------------------------


def _rgb_to_ihs(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    i = (r + g + b) / 3.0
    sqrt6 = math.sqrt(6.0)
    v1 = (2 * r - g - b) / sqrt6
    v2 = (g - b) / math.sqrt(2.0)
    h = np.arctan2(v2, v1)
    s = np.hypot(v1, v2)
    return i, h, s


def _ihs_to_rgb(i: np.ndarray, h: np.ndarray, s: np.ndarray) -> np.ndarray:
    sqrt6 = math.sqrt(6.0)
    v1 = s * np.cos(h)
    v2 = s * np.sin(h)
    r = i + v1 / sqrt6 + v2 / math.sqrt(2.0)
    g = i - 2 * v1 / sqrt6 + v2 / math.sqrt(2.0)
    b = i + v1 / sqrt6 - 2 * v2 / math.sqrt(2.0)
    return np.stack([r, g, b], axis=-1)


def pansharp(
    ms: np.ndarray,
    pan: np.ndarray,
    method: str = "hpf",
    alpha: float = 1.0,
    sigma: float = 2.0,
) -> np.ndarray:
    """Fuse low-resolution multispectral bands with a high-resolution pan band.

    The output has the spatial dimensions of `pan`; `ms` is resampled to that
    grid first. Methods: 'brovey', 'ihs', 'hpf' (high-pass detail injection),
    'sfim' (smoothing-filter-based intensity modulation).
    """
    ms_arr = np.asarray(ms, dtype=np.float64)
    if ms_arr.ndim == 2:
        ms_arr = ms_arr[..., None]
    pan_arr = np.asarray(pan, dtype=np.float64)
    shape = pan_arr.shape[:2]
    ms_up = resample_to_shape(ms_arr, shape, "bilinear").astype(np.float64)
    ms_up[ms_up <= -9000] = np.nan
    pan_c = np.where(pan_arr > -9000, pan_arr, np.nan)
    valid = np.isfinite(pan_c)
    nb = ms_up.shape[-1]
    out = np.empty((shape[0], shape[1], nb), dtype=np.float64)

    if method == "brovey":
        s = np.nansum(ms_up, axis=-1)
        mean_s = float(np.nanmean(s))
        mean_p = float(np.nanmean(pan_c))
        pan_scaled = pan_c * (mean_s / max(mean_p, 1e-6))
        for b in range(nb):
            out[..., b] = ms_up[..., b] * pan_scaled / np.maximum(s, 1e-4)
    elif method == "ihs":
        i_orig, h, sat = _rgb_to_ihs(ms_up[..., :3])
        pan_mean = float(np.nanmean(pan_c))
        i_mean = float(np.nanmean(i_orig))
        pan_std = float(np.nanstd(pan_c))
        i_std = float(np.nanstd(i_orig))
        pan_match = (pan_c - pan_mean) * (i_std / max(pan_std, 1e-6)) + i_mean
        rgb_fused = _ihs_to_rgb(pan_match, h, sat)
        for b in range(min(3, nb)):
            out[..., b] = rgb_fused[..., b]
        low = ndimage.gaussian_filter(np.nan_to_num(pan_c, nan=0.0), sigma=sigma)
        detail = pan_c - low
        for b in range(3, nb):
            sd = float(np.nanstd(ms_up[..., b]))
            sp = float(np.nanstd(detail))
            out[..., b] = ms_up[..., b] + alpha * detail * (sd / max(sp, 1e-6))
    elif method == "hpf":
        low = ndimage.gaussian_filter(np.nan_to_num(pan_c, nan=0.0), sigma=sigma)
        detail = pan_c - low
        sp = float(np.nanstd(detail))
        for b in range(nb):
            sb = float(np.nanstd(ms_up[..., b]))
            out[..., b] = ms_up[..., b] + alpha * detail * (sb / max(sp, 1e-6))
    elif method == "sfim":
        low = ndimage.gaussian_filter(np.nan_to_num(pan_c, nan=0.0), sigma=sigma)
        ratio = pan_c / np.maximum(low, 1e-4)
        for b in range(nb):
            out[..., b] = ms_up[..., b] * ratio
    else:
        raise ValueError("method must be brovey, ihs, hpf or sfim")

    out = np.where(valid[..., None] & np.isfinite(out), out, NODATA)
    return (
        np.clip(out, 0.0, 1.5).astype(np.float32)[..., 0]
        if nb == 1
        else np.clip(out, 0.0, 1.5).astype(np.float32)
    )


def pansharp_quality(ms: np.ndarray, fused: np.ndarray, pan: np.ndarray) -> dict:
    """Diagnostic metrics: per-band bias, correlation and global ERGAS-like error."""
    ms_arr = np.asarray(ms, dtype=np.float64)
    if ms_arr.ndim == 2:
        ms_arr = ms_arr[..., None]
    fused_arr = np.asarray(fused, dtype=np.float64)
    if fused_arr.ndim == 2:
        fused_arr = fused_arr[..., None]
    up = resample_to_shape(ms_arr, fused_arr.shape[:2])
    ok = (up > -9000) & (fused_arr > -9000)
    bias = []
    corr = []
    rmse = []
    for b in range(min(up.shape[-1], fused_arr.shape[-1])):
        m = ok[..., b]
        x, y = up[..., b][m], fused_arr[..., b][m]
        if x.size < 4:
            continue
        bias.append(float(np.mean(y) - np.mean(x)))
        rmse.append(float(np.sqrt(np.mean((y - x) ** 2))))
        sx, sy = np.std(x), np.std(y)
        corr.append(float(np.corrcoef(x, y)[0, 1]) if sx > 1e-8 and sy > 1e-8 else 0.0)
    pan_scale = float(np.nanmean(pan[pan > -9000])) if np.any(pan > -9000) else 1.0
    ergas = (
        100.0 * math.sqrt(np.mean([(r / max(pan_scale, 1e-6)) ** 2 for r in rmse]))
        if rmse
        else 0.0
    )
    return {
        "bias": bias,
        "correlation": corr,
        "rmse": rmse,
        "ergas_like": ergas,
    }


# ---------------------------------------------------------------------------
# 8. Quality assessment
# ---------------------------------------------------------------------------


def scene_qa(
    data: np.ndarray,
    qa_map: np.ndarray | None = None,
    aot: np.ndarray | None = None,
    wv: np.ndarray | None = None,
) -> dict:
    """Compute scene-level coverage, atmospheric and per-band reflectance stats."""
    arr = np.asarray(data, dtype=np.float64)
    if arr.ndim == 2:
        arr = arr[..., None]
    valid = _valid3d(arr)
    nb = arr.shape[-1]
    # Bands with no surface signal (e.g. 1.375 um cirrus channel where
    # atmospheric transmission is ~1e-4) are intentionally NODATA; they must
    # not drag the scene-wide valid-pixel percentage down to zero.
    band_frac = np.mean(valid, axis=(0, 1))
    active = band_frac > 0.01
    valid_pct = (
        round(100.0 * float(np.mean(np.all(valid[..., active], axis=-1))), 2)
        if np.any(active)
        else 0.0
    )
    report = {
        "rows": int(arr.shape[0]),
        "cols": int(arr.shape[1]),
        "bands": nb,
        "active_bands": int(np.sum(active)),
        "excluded_bands": [int(i + 1) for i in np.where(~active)[0]],
        "valid_pixel_pct": valid_pct,
        "band_stats": [],
    }
    for b in range(nb):
        v = arr[..., b][valid[..., b]]
        if v.size:
            report["band_stats"].append(
                {
                    "band": b + 1,
                    "min": round(float(np.percentile(v, 1)), 4),
                    "median": round(float(np.median(v)), 4),
                    "max": round(float(np.percentile(v, 99)), 4),
                    "valid_pct": round(100.0 * float(np.mean(valid[..., b])), 2),
                }
            )
        else:
            report["band_stats"].append({"band": b + 1, "valid_pct": 0.0})
    if qa_map is not None:
        q = np.asarray(qa_map)
        total = max(int(np.sum(q > -9000)), 1)
        for name, code in QA_CODES.items():
            if name == "clear":
                continue
            report[name + "_pct"] = round(100.0 * float(np.sum(q == code)) / total, 2)
        report["clear_pct"] = round(100.0 * float(np.sum(q == 0)) / total, 2)
    if aot is not None:
        a = np.asarray(aot, dtype=np.float64)
        a = a[(a > -9000) & np.isfinite(a)]
        if a.size:
            report["aot550_median"] = round(float(np.median(a)), 4)
    if wv is not None:
        w = np.asarray(wv, dtype=np.float64)
        w = w[(w > -9000) & np.isfinite(w)]
        if w.size:
            report["wv_median_g_cm2"] = round(float(np.median(w)), 4)
    return report
