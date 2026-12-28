############################################################################
#
# LIBRARY:       rsprep_sources.py (shared library)
# AUTHOR(S):    LanQi
# ORGANIZATION: School of Gannan Normal University
# ADVISOR:      Associate Professor Wang Dehui from Gannan Normal University
# PURPOSE:      Controlled remote-sensing source adapter for i.rsprep.suite.
# VERSION:      1.0.0
# COPYRIGHT:    (C) 2026 LanQi (School of Gannan Normal University）
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
# LICENSE:      GPL-2.0-or-later (see LICENSE)
#
############################################################################
"""Controlled remote-sensing source adapter for i.rsprep.suite.

Goal: accept *any* remote-sensing image and produce a normalized spectral /
radiometric / geometric profile for the 12 controlled data-source groups;
out-of-scope sensors degrade gracefully to ``generic`` with an explicit notice.

Evidence hierarchy (highest priority first):
    1. Explicit user override (sensor / wavelength / quantification options)
    2. Official product metadata (MTL, SAFE XML, vendor XML, STAC/JSON, HDR)
    3. GDAL per-band tags and descriptions (wavelength, scale, offset, Esun)
    4. Sensor preset selected from 49 controlled definitions (+ 3 generic files)
    5. Filename alias / spectral-role inference / band-index fallback

Non-optical modalities (SAR, thermal infrared) are detected explicitly and
routed through a degraded chain rather than being pushed through the VNIR/SWIR
radiative-transfer LUT, where they would produce meaningless reflectance.
"""

from __future__ import annotations

import datetime as dt
import glob
import json
import math
import os
import re
from typing import Dict, List, Optional, Sequence, Tuple

import rsprep_core as rc

try:
    import rasterio
except ImportError:  # pragma: no cover
    rasterio = None

try:
    import xml.etree.ElementTree as ET
except ImportError:  # pragma: no cover
    ET = None

__all__ = [
    "CONTROLLED_PRESETS",
    "SOURCE_CATALOG",
    "SOURCE_SCOPE",
    "SUPPORTED_METADATA_FORMATS",
    "alias_to_preset",
    "describe_source_scope",
    "detect_modality",
    "gdal_band_tags",
    "is_in_controlled_scope",
    "list_controlled_presets",
    "list_presets",
    "parse_envi_header",
    "parse_generic_metadata",
    "preset_for_modality",
    "resolve_scene_profile",
    "source_group_of",
]

# ---------------------------------------------------------------------------
# Satellite / sensor alias catalogue (all names compared case-insensitively)
# ---------------------------------------------------------------------------
SOURCE_CATALOG: dict[str, str] = {}


def _config_dir():
    """Locate the controlled sensor presets across source and installed layouts."""
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(here, "config"),
        os.path.join(here, "..", "config"),
        os.path.join(here, "..", "etc", "i.rsprep.suite", "config"),
    ]
    gisbase = os.environ.get("GISBASE")
    if gisbase:
        candidates.append(os.path.join(gisbase, "etc", "i.rsprep.suite", "config"))
    for candidate in candidates:
        if glob.glob(os.path.join(candidate, "*.json")):
            return candidate
    return candidates[0]


# Auto-populate canonical preset names first
_CFG_DIR = _config_dir()
for _p in glob.glob(os.path.join(_CFG_DIR, "*.json")):
    _key = os.path.splitext(os.path.basename(_p))[0]
    SOURCE_CATALOG[_key] = _key
    SOURCE_CATALOG[_key.replace("_", "-")] = _key
    SOURCE_CATALOG[_key.replace("_", " ")] = _key

_ALIASES: dict[str, str] = {
    # --- Sentinel / Copernicus ---
    "sentinel-2": "sentinel2_msi",
    "sentinel2": "sentinel2_msi",
    "sentinel-2a": "sentinel2_msi",
    "sentinel-2b": "sentinel2_msi",
    "s2": "sentinel2_msi",
    "s2a": "sentinel2_msi",
    "s2b": "sentinel2_msi",
    "s2-msi": "sentinel2_msi",
    "msi": "sentinel2_msi",
    "msil1c": "sentinel2_msi",
    "msil2a": "sentinel2_l2a",
    "哨兵二号": "sentinel2_msi",
    "哨兵2": "sentinel2_msi",
    "sentinel-3": "sentinel3_olci",
    "s3": "sentinel3_olci",
    "olci": "sentinel3_olci",
    "sentinel-3a": "sentinel3_olci",
    "sentinel-3b": "sentinel3_olci",
    "哨兵三号": "sentinel3_olci",
    "sentinel-1": "generic_sar",
    "sentinel1": "generic_sar",
    "s1": "generic_sar",
    "s1a": "generic_sar",
    "s1b": "generic_sar",
    "s1c": "generic_sar",
    "哨兵一号": "generic_sar",
    # --- Landsat ---
    "landsat-1": "landsat1_mss",
    "landsat-2": "landsat1_mss",
    "landsat-3": "landsat1_mss",
    "landsat1": "landsat1_mss",
    "mss": "landsat1_mss",
    "陆地卫星1": "landsat1_mss",
    "landsat-4": "landsat4_tm",
    "landsat4": "landsat4_tm",
    "tm": "landsat4_tm",
    "landsat-5": "landsat5_tm",
    "landsat5": "landsat5_tm",
    "lt05": "landsat5_tm",
    "landsat-7": "landsat7_etm",
    "landsat7": "landsat7_etm",
    "etm+": "landsat7_etm",
    "etm": "landsat7_etm",
    "le07": "landsat7_etm",
    "landsat-8": "landsat8_oli",
    "landsat8": "landsat8_oli",
    "oli": "landsat8_oli",
    "lc08": "landsat8_oli",
    "ld08": "landsat8_oli",
    "landsat-9": "landsat9_oli",
    "landsat9": "landsat9_oli",
    "oli-2": "landsat9_oli",
    "lc09": "landsat9_oli",
    "ld09": "landsat9_oli",
    "tirs": "generic_thermal",
    "tirs-1": "generic_thermal",
    "tirs-2": "generic_thermal",
    "陆地卫星8": "landsat8_oli",
    "陆地卫星9": "landsat9_oli",
    # --- NASA / NOAA / ESA ---
    "aster": "aster_terra",
    "terra-aster": "aster_terra",
    "ast_l1t": "aster_terra",
    "modis": "modis_terra",
    "terra-modis": "modis_terra",
    "mod09": "modis_terra",
    "mod09ga": "modis_terra",
    "mod09q1": "modis_terra",
    "aqua-modis": "modis_aqua",
    "myd09": "modis_aqua",
    "myd09ga": "modis_aqua",
    "viirs": "viirs_npp",
    "suomi-npp": "viirs_npp",
    "npp": "viirs_npp",
    "noaa-20": "viirs_npp",
    "noaa-21": "viirs_npp",
    "jp1": "viirs_npp",
    "vnp09ga": "viirs_npp",
    "vnp09": "viirs_npp",
    "vj109": "viirs_npp",
    "avhrr": "avhrr_noaa",
    "noaa-19": "avhrr_noaa",
    "metop-avhrr": "avhrr_noaa",
    "meris": "meris_envisat",
    "envisat": "meris_envisat",
    "hyperion": "eo1_hyperion",
    "eo-1": "eo1_hyperion",
    "eo1": "eo1_hyperion",
    "prisma": "prisma",
    "enmap": "enmap",
    "desis": "desis",
    # --- High-resolution international ---
    "worldview-2": "worldview2",
    "worldview2": "worldview2",
    "wv2": "worldview2",
    "worldview-3": "worldview3",
    "worldview3": "worldview3",
    "wv3": "worldview3",
    "worldview-4": "worldview4",
    "worldview4": "worldview4",
    "wv4": "worldview4",
    "quickbird": "quickbird",
    "qb": "quickbird",
    "ikonos": "ikonos",
    "geoeye": "geoeye1",
    "geoeye-1": "geoeye1",
    "ge01": "geoeye1",
    "pleiades": "pleiades",
    "pleiades-neo": "pleiades",
    "pléiades": "pleiades",
    "phr": "pleiades",
    "spot-5": "spot5_hrg",
    "spot5": "spot5_hrg",
    "spot-6": "spot7",
    "spot-7": "spot7",
    "spot6": "spot7",
    "spot7": "spot7",
    "skysat": "skysat",
    "rapideye": "rapideye",
    "re": "rapideye",
    "planet": "planetscope",
    "psb": "planetscope",
    "planetscope": "planetscope",
    "dove": "planetscope",
    "superdove": "superdove",
    "pelican": "superdove",
    "kompsat": "kompsat3",
    "kompsat-3": "kompsat3",
    "kompsat-3a": "kompsat3a",
    "kompsat-5": "kompsat5",
    "arirang": "kompsat3",
    "arirang-3": "kompsat3",
    "alos": "alos_avnir2",
    "alos-2": "alos_avnir2",
    "avnir-2": "alos_avnir2",
    "formosat-5": "formosat5",
    "formosat-8": "formosat5",
    "resourcesat": "resourcesat_liss3",
    "liss-3": "resourcesat_liss3",
    "liss-4": "resourcesat_liss3",
    "cartosat": "resourcesat_liss3",
    # --- Domestic: 高分 / 资源 / 环境 / 气象 / 海洋 / 商业 ---
    "高分一号": "gfen1_wfv",
    "高分1号": "gfen1_wfv",
    "gf-1": "gfen1_wfv",
    "gf1": "gfen1_wfv",
    "gf1_pms": "gfen1_pms",
    "gf-1_pms": "gfen1_pms",
    "gf1_wfv": "gfen1_wfv",
    "gf-1_wfv": "gfen1_wfv",
    "高分二号": "gfen2_pms",
    "高分2号": "gfen2_pms",
    "gf-2": "gfen2_pms",
    "gf2": "gfen2_pms",
    "高分三号": "generic_sar",
    "gf-3": "generic_sar",
    "gf3": "generic_sar",
    "高分四号": "gfen4_pms",
    "gf-4": "gfen4_pms",
    "gf4": "gfen4_pms",
    "高分五号": "gfen5_vims",
    "gf-5": "gfen5_vims",
    "gf5": "gfen5_vims",
    "高分六号": "gfen6_wfv",
    "gf-6": "gfen6_wfv",
    "gf6": "gfen6_wfv",
    "gf6_wfv": "gfen6_wfv",
    "gf6_pms": "gfen6_pms",
    "高分七号": "gfen7_mux",
    "gf-7": "gfen7_mux",
    "gf7": "gfen7_mux",
    "资源一号": "zy1_02c",
    "zy-1": "zy1_02c",
    "zy1": "zy1_02c",
    "zy1_02c": "zy1_02c",
    "zy-1_02c": "zy1_02c",
    "资源二号": "zy2",
    "zy-2": "zy2",
    "zy2": "zy2",
    "资源三号": "zy3_mux",
    "资源3号": "zy3_mux",
    "zy-3": "zy3_mux",
    "zy3": "zy3_mux",
    "zy3_mux": "zy3_mux",
    "zy3_tlc": "zy3_tlc",
    "资源四号": "zy4_hsi",
    "zy-4": "zy4_hsi",
    "zy4": "zy4_hsi",
    "环境减灾": "hj1_ccd",
    "环境一号": "hj1_ccd",
    "hj-1a": "hj1_ccd",
    "hj-1b": "hj1_ccd",
    "hj1": "hj1_ccd",
    "hj1_ccd": "hj1_ccd",
    "hj1_hsi": "hj1_hsi",
    "hj-1a_hsi": "hj1_hsi",
    "hj-2a": "hj2_ccd",
    "hj-2b": "hj2_ccd",
    "hj2": "hj2_ccd",
    "吉林一号": "jilin1",
    "吉林1号": "jilin1",
    "jl1": "jilin1",
    "jilin-1": "jilin1",
    "高景一号": "superview1",
    "高景二号": "superview1",
    "sv-1": "superview1",
    "superview": "superview1",
    "superview-1": "superview1",
    "superview-2": "superview1",
    "北京二号": "beijing2",
    "北京三号": "beijing3",
    "bj-2": "beijing2",
    "bj-3": "beijing3",
    "天绘一号": "tianhui1",
    "天绘二号": "tianhui1",
    "th-1": "tianhui1",
    "th-2": "tianhui1",
    "风云三号": "fengyun3_mersi",
    "fy-3": "fengyun3_mersi",
    "fy3": "fengyun3_mersi",
    "mersi": "fengyun3_mersi",
    "风云四号": "fengyun4_agri",
    "fy-4": "fengyun4_agri",
    "agri": "fengyun4_agri",
    "fy4": "fengyun4_agri",
    "海洋一号": "haiyang1_cocts",
    "hy-1": "haiyang1_cocts",
    "hy1c": "haiyang1_cocts",
    "hy1d": "haiyang1_cocts",
    "cocts": "haiyang1_cocts",
    "珠海一号": "zhuhai1_ohs",
    "ohs": "zhuhai1_ohs",
    "zh-1": "zhuhai1_ohs",
    "中巴地球资源": "cbers4_mux",
    "cbers-4": "cbers4_mux",
    "cbers-4a": "cbers4a_mux",
    "cbers4a": "cbers4a_mux",
    "cbers": "cbers4_mux",
    "awfi": "cbers4_awfi",
    # --- Generic / non-optical modalities ---
    "rgb": "generic_rgb",
    "uav": "generic_rgb",
    "drone": "generic_rgb",
    "thermal": "generic_thermal",
    "tir": "generic_thermal",
    "lst": "generic_thermal",
    "热红外": "generic_thermal",
    "sar": "generic_sar",
    "radarsat": "generic_sar",
    "terrasar": "generic_sar",
    "cosmo-skymed": "generic_sar",
    "capella": "generic_sar",
    "iceye": "generic_sar",
    "合成孔径雷达": "generic_sar",
}
SOURCE_CATALOG.update(_ALIASES)

# ---------------------------------------------------------------------------
# Controlled source scope (research delivery profile)
# ---------------------------------------------------------------------------
# The full 69-preset library remains available as an extensible archive, while
# the runtime auto-identification scope is deliberately limited to the eleven
# mission families / categories below. Anything outside this scope is degraded
# to a generic optical / SAR / thermal channel with an explicit notice instead
# of silently applying a mismatched radiative-transfer preset.
SOURCE_SCOPE: dict[str, tuple[str, ...]] = {
    "Sentinel-2 (ESA)": ("sentinel2_msi", "sentinel2_l2a"),
    "Sentinel-1 (ESA)": ("generic_sar",),
    "Landsat-8 / 9 (USGS/NASA)": ("landsat8_oli", "landsat9_oli"),
    "MODIS / VIIRS (NASA)": ("modis_terra", "modis_aqua", "viirs_npp"),
    "高分系列 GF": (
        "gfen1_pms",
        "gfen1_wfv",
        "gfen2_pms",
        "gfen4_pms",
        "gfen5_vims",
        "gfen6_pms",
        "gfen6_wfv",
        "gfen7_mux",
    ),
    "HJ 环境星": ("hj1_ccd", "hj1_hsi", "hj2_ccd"),
    "ZY 资源卫星": ("zy1_02c", "zy2", "zy3_mux", "zy3_tlc", "zy4_hsi"),
    "SAR 雷达影像": ("generic_sar",),
    "高分辨率商业影像": (
        "worldview2",
        "worldview3",
        "worldview4",
        "quickbird",
        "ikonos",
        "geoeye1",
        "pleiades",
        "skysat",
        "rapideye",
        "planetscope",
        "superdove",
        "superview1",
        "beijing2",
        "beijing3",
        "jilin1",
        "kompsat3",
        "kompsat3a",
        "kompsat5",
        "alos_avnir2",
        "formosat5",
        "tianhui1",
        "resourcesat_liss3",
    ),
    "SPOT": ("spot5_hrg", "spot7"),
    "QuickBird": ("quickbird",),
    "无人机影像": ("generic_rgb",),
}

CONTROLLED_PRESETS: frozenset = frozenset(
    p for members in SOURCE_SCOPE.values() for p in members
)
GENERIC_FALLBACKS: frozenset = frozenset(
    ("generic", "generic_rgb", "generic_sar", "generic_thermal")
)

# UAV / drone identifiers belong to the controlled "无人机影像" category
for _uav_alias in (
    "无人机",
    "无人机影像",
    "dji",
    "大疆",
    "micasense",
    "rededge",
    "uav_rgb",
    "uav_multispectral",
    "phantom",
    "mavic",
):
    _ALIASES[_uav_alias] = "generic_rgb"
SOURCE_CATALOG.update(_ALIASES)

SUPPORTED_METADATA_FORMATS = (
    "landsat_mtl",
    "sentinel2_xml",
    "vendor_xml",
    "stac_json",
    "scene_json",
    "envi_hdr",
    "generic_kv",
    "hdf_attrs",
    "gdal_tags",
)


def list_presets() -> list[str]:
    """Return all available sensor preset names (full archive)."""
    return sorted(
        os.path.splitext(os.path.basename(p))[0]
        for p in glob.glob(os.path.join(_CFG_DIR, "*.json"))
    )


def list_controlled_presets() -> list[str]:
    """Return only the presets enabled in the controlled research scope."""
    return sorted(CONTROLLED_PRESETS)


def source_group_of(preset: str) -> str | None:
    """Return the controlled source category a preset belongs to, if any."""
    key = str(preset or "").lower().strip()
    for group, members in SOURCE_SCOPE.items():
        if key in members:
            return group
    return None


def describe_source_scope() -> str:
    """Human-readable summary of the controlled data-source scope."""
    return "; ".join("{}: {}".format(g, ", ".join(m)) for g, m in SOURCE_SCOPE.items())


def is_in_controlled_scope(preset: str) -> bool:
    """True when a preset belongs to the controlled scope or is a generic fallback."""
    key = str(preset or "").lower().strip()
    return key in CONTROLLED_PRESETS or key in GENERIC_FALLBACKS


# Pre-normalised alias index: avoids repeated re.sub / re.compile on every
# filename during automatic sensor discovery (longest-alias-first order).
_NORM_CATALOG = []
for _k, _v in SOURCE_CATALOG.items():
    _nk = re.sub(r"[\s_\-]+", "", _k.lower())
    if len(_nk) < 2:
        continue
    _pat = (
        re.compile(
            r"(?<![a-z0-9])"
            + r"[\s_\-]*".join(re.escape(c) for c in _nk)
            + r"(?![a-z0-9])"
        )
        if len(_nk) <= 3
        else None
    )
    _NORM_CATALOG.append((_nk, _v, _pat, is_in_controlled_scope(_v)))
_NORM_CATALOG.sort(key=lambda _row: -len(_row[0]))


def alias_to_preset(alias: str, *, controlled: bool = False) -> str | None:
    """Resolve a satellite / sensor alias to a built-in preset name.

    With ``controlled=True``, specific presets outside :data:`SOURCE_SCOPE`
    are not resolved, so auto-detection never applies an out-of-scope
    radiative-transfer configuration.
    """
    raw = str(alias or "").lower().strip()
    key = re.sub(r"[\s_\-]+", "", raw)
    if key in SOURCE_CATALOG:
        preset = SOURCE_CATALOG[key]
        return preset if (not controlled or is_in_controlled_scope(preset)) else None
    # Thermal-only Landsat TIRS products must not collapse to the OLI preset
    if "tirs" in key and "oli" not in key:
        return "generic_thermal"
    # Longest-alias-first substring match on normalized text; short aliases
    # require token boundaries on the original string so "s1" cannot match
    # "scene" while "WV3_..." still resolves to worldview3.
    for nk, v, pat, in_scope in _NORM_CATALOG:
        if nk not in key:
            continue
        if controlled and not in_scope:
            continue
        if pat is not None and not pat.search(raw):
            continue
        return v
    return None


def preset_for_modality(modality: str) -> str:
    return {
        "sar": "generic_sar",
        "thermal": "generic_thermal",
        "hyperspectral": "generic_hyperspectral",
    }.get(modality, "generic_rgb")


def _wl_from_text(text: str) -> float | None:
    m = re.search(
        r"(?:^|[^0-9.])(0\.[3-9]\d{1,4}|1\.\d{1,4}|2\.[0-4]\d{1,4}|3\.[0-9]\d{1,4}|[5-9]\d{2}|1\d{3}|2[0-4]\d{2}|3[0-9]{3}|1[0-4]\d{4})\s*(?:um|µm|μm|nm|microns?)?(?=$|[^0-9])",
        str(text or "").lower(),
    )
    if not m:
        return None
    val = float(m.group(1))
    if val > 100:  # nanometers (or GHz handled by caller)
        val /= 1000.0
    if 0.28 <= val <= 25.0:
        return val
    return None


def _num(value) -> float | None:
    return rc._num(value)


def _parse_number_list(text: str) -> list[float]:
    """Parse ENVI-style ``{ 0.45, 0.56 }`` or comma/space separated numbers."""
    if not text:
        return []
    body = text.strip().strip("{}()[]")
    parts = re.split(r"[,;\s]+", body)
    out = []
    for p in parts:
        v = _num(p)
        if v is not None:
            out.append(float(v))
    return out


def parse_envi_header(path: str) -> dict:
    """Parse an ENVI .hdr header into wavelengths, scale and acquisition info."""
    out: dict[str, object] = {"format": "envi_hdr"}
    if not path or not os.path.isfile(path):
        return out
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        lines = fh.read().splitlines()
    kv: dict[str, str] = {}
    for line in lines:
        if "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip().lower()] = v.strip()
    out["raw"] = kv
    units = str(kv.get("wavelength units", "nanometers")).lower()
    factor = 1.0 if ("microm" in units or "um" in units or "µm" in units) else 0.001
    wl = _parse_number_list(kv.get("wavelength", ""))
    if wl:
        out["wavelengths_um"] = [round(w * factor if w > 0.3 else w, 5) for w in wl]
    fwhm = _parse_number_list(kv.get("fwhm", ""))
    if fwhm:
        out["fwhm_um"] = [round(w * factor, 5) for w in fwhm]
    for key in ("reflectance scale factor", "scale factor"):
        sc = _num(kv.get(key))
        if sc and sc != 1.0:
            out["quantification"] = 1.0 / sc
            break
    if kv.get("data ignore value"):
        out["nodata"] = _num(kv.get("data ignore value"))
    if kv.get("sensor type"):
        out["sensor_hint"] = kv["sensor type"]
    if kv.get("acquisition time"):
        out["time"] = kv["acquisition time"]
    if kv.get("default bands"):
        out["default_bands"] = _parse_number_list(kv["default bands"])
    mi = kv.get("map info", "")
    if mi:
        parts = [p.strip() for p in mi.split(",")]
        if len(parts) >= 6:
            px, py = _num(parts[5]), _num(parts[6])
            if px and py:
                out["pixel_size_m"] = abs(float(px))
    return out


def gdal_band_tags(path: str) -> dict:
    """Extract per-band wavelength / radiometry from GDAL tags and descriptions."""
    out: dict[str, object] = {
        "wavelengths_um": [],
        "band_names": [],
        "solar_irradiance": [],
        "gain": [],
        "offset": [],
        "unit": "um",
        "tags": {},
    }
    if rasterio is None or not os.path.isfile(path):
        return out
    try:
        with rasterio.open(path) as src:
            out["tags"] = dict(src.tags() or {})
            unit = str(out["tags"].get("WAVELENGTH_UNIT", "um")).lower()
            factor = 1.0 if ("microm" in unit or "um" in unit) else 0.001
            out["unit"] = "um" if factor == 1.0 else "nm"
            for i in range(1, src.count + 1):
                tags = src.tags(i) or {}
                desc = src.descriptions[i - 1] or ""
                wl = _num(
                    tags.get("CENTRALWAVELENGTH")
                    or tags.get("CENTRAL_WAVELENGTH")
                    or tags.get("WAVELENGTH")
                )
                if wl is None:
                    wl = _wl_from_text(desc)
                if wl is not None and wl > 50:
                    wl *= factor
                out["wavelengths_um"].append(wl)
                out["band_names"].append(desc or tags.get("NAME", ""))
                esun = _num(tags.get("SOLAR_IRRADIANCE") or tags.get("ESUN"))
                out["solar_irradiance"].append(esun)
                gain = _num(
                    tags.get("REFLECTANCE_MULT")
                    or tags.get("SCALE")
                    or tags.get("GAIN")
                )
                offset = _num(tags.get("REFLECTANCE_ADD") or tags.get("OFFSET"))
                out["gain"].append(gain)
                out["offset"].append(offset)
    except Exception:
        pass
    return out


def _norm_key(tag: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(tag or "").lower())


def _find_text(by_tag: dict[str, list], *keys: str) -> str | None:
    for key in keys:
        nk = _norm_key(key)
        for tag, elems in by_tag.items():
            if _norm_key(tag) == nk:
                for e in elems:
                    if e.text and e.text.strip():
                        return e.text.strip()
                for e in elems:
                    for k, v in e.attrib.items():
                        if _norm_key(k) == nk and v:
                            return v.strip()
    return None


def _find_attr(
    by_tag: dict[str, list], element_tag: str, *attr_names: str
) -> str | None:
    nk = _norm_key(element_tag)
    for tag, elems in by_tag.items():
        if _norm_key(tag) == nk:
            for e in elems:
                for k, v in e.attrib.items():
                    if _norm_key(k) in [_norm_key(a) for a in attr_names] and v:
                        return v.strip()
    return None


def parse_generic_metadata(path: str) -> dict:
    """Parse vendor XML / JSON / ENVI HDR / generic key-value metadata.

    Returns a normalized dict with ``format``, optional ``sensor_hint``,
    ``sza_deg``, ``solar_azimuth_deg``, ``date`` / ``time``,
    ``quantification``, ``wavelengths_um``, ``calibration`` and ``product_level``.
    """
    out: dict[str, object] = {"format": "unknown", "source": path}
    if not path or not os.path.isfile(path):
        return out
    low = path.lower()
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return out

    if low.endswith(".hdr") or low.endswith(".hrc"):
        out.update(parse_envi_header(path))
        return out

    if low.endswith(".xml"):
        if ET is None:
            return out
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            return out
        if "msil" in text.lower() and "QUANTIFICATION_VALUE" in text:
            try:
                out.update(rc.parse_sentinel2_xml(text))
                return out
            except Exception:
                pass
        by_tag: dict[str, list] = {}
        for elem in root.iter():
            by_tag.setdefault(elem.tag.rsplit("}", 1)[-1], []).append(elem)
        out["format"] = "vendor_xml"
        for key in ("sensor_hint",):
            val = _find_text(
                by_tag,
                "SENSOR_ID",
                "SENSOR",
                "SENSORNAME",
                "SENSOR_NAME",
                "INSTRUMENT",
                "INSTRUMENT_ID",
                "PLATFORM_ID",
                "PLATFORM",
                "SATELLITE",
                "SATELLITE_ID",
                "SPACECRAFT_ID",
            ) or _find_attr(by_tag, "product", "sensor", "satellite", "instrument")
            if val:
                out[key] = val
        elev = _num(
            _find_text(
                by_tag,
                "SUN_ELEVATION",
                "IlluminationElevationAngle",
                "SUN_ELEVATION_ANGLE",
                "SolarElevationAngle",
            )
        )
        sza = _num(
            _find_text(
                by_tag,
                "SUN_ZENITH_ANGLE",
                "ZENITH_ANGLE",
                "IlluminationZenithAngle",
                "SolarZenithAngle",
            )
        )
        if elev is not None:
            out["sza_deg"] = 90.0 - elev
        elif sza is not None:
            out["sza_deg"] = sza
        az = _num(
            _find_text(
                by_tag,
                "SUN_AZIMUTH",
                "IlluminationAzimuthAngle",
                "AZIMUTH_ANGLE",
                "SolarAzimuthAngle",
            )
        )
        if az is not None:
            out["solar_azimuth_deg"] = az
        when = _find_text(
            by_tag,
            "SENSING_TIME",
            "AcquisitionDateTime",
            "ACQUISITION_TIME",
            "PRODUCT_START_TIME",
            "acquisitionTime",
        ) or _find_attr(by_tag, "product", "acquisitionTime", "datetime")
        date = _find_text(by_tag, "ACQUISITION_DATE", "PRODUCT_DATE", "date") or (
            when[:10] if when else None
        )
        if when:
            out["time"] = when
        if date:
            out["date"] = date
        quant = _num(
            _find_text(
                by_tag,
                "QUANTIFICATION_VALUE",
                "QUANTIZE_CAL_MAX_BAND_1",
                "QuantificationValue",
                "SCALE_FACTOR",
            )
        )
        if quant:
            out["quantification"] = quant
        lvl = _find_text(
            by_tag,
            "PRODUCT_LEVEL",
            "PRODUCT_LEVEL",
            "processingLevel",
            "PROCESSING_LEVEL",
        )
        if lvl:
            out["product_level"] = lvl
        # WorldView / Pleiades / Kompsat style band wavelength table
        wl_map: dict[str, float] = {}
        for elem in root.iter():
            tname = elem.tag.rsplit("}", 1)[-1].lower()
            if "band" in tname and not tname.endswith("s"):
                bname = (
                    elem.attrib.get("id")
                    or elem.attrib.get("name")
                    or elem.attrib.get("number")
                    or ""
                )
                for child in elem.iter():
                    ct = child.tag.rsplit("}", 1)[-1].lower()
                    if "wavelength" in ct and child.text:
                        bname = bname or (child.attrib.get("band_id", ""))
                        wl = _wl_from_text(child.text)
                        if wl is not None and bname:
                            wl_map[str(bname)] = wl
                        break
        if wl_map:
            out["band_wavelengths"] = wl_map
        return out

    if low.endswith(".json"):
        try:
            obj = json.loads(text)
        except ValueError:
            return out
        if not isinstance(obj, dict):
            return out
        out["format"] = "stac_json" if "properties" in obj else "scene_json"
        props = obj.get("properties") if isinstance(obj.get("properties"), dict) else {}
        merged = dict(obj)
        merged.update(props)
        # STAC / Planet / custom JSON field aliases
        for key in (
            "sensor",
            "sensor_id",
            "platform",
            "constellation",
            "instruments",
            "satellite",
            "sensor_hint",
        ):
            val = merged.get(key)
            if val:
                if isinstance(val, list):
                    val = val[0]
                out["sensor_hint"] = str(val)
                break
        for key in ("datetime", "acquired", "sensing_time", "date", "acquisition_time"):
            if merged.get(key):
                out["time"] = str(merged[key])
                out["date"] = str(merged[key])[:10]
                break
        for key in (
            "view:sun_elevation",
            "sun_elevation",
            "sunElevation",
            "ILLUMINATION_ELEVATION",
        ):
            if _num(merged.get(key)) is not None:
                out["sza_deg"] = 90.0 - float(merged[key])
                break
        for key in (
            "view:sun_azimuth",
            "sun_azimuth",
            "sunAzimuth",
            "ILLUMINATION_AZIMUTH",
        ):
            if _num(merged.get(key)) is not None:
                out["solar_azimuth_deg"] = float(merged[key])
                break
        for key in ("quantification", "QUANTIFICATION_VALUE", "scale"):
            if _num(merged.get(key)) is not None:
                out["quantification"] = float(merged[key])
                break
        for key in ("product_level", "processingLevel", "level"):
            if merged.get(key):
                out["product_level"] = str(merged[key])
                break
        if isinstance(merged.get("calibration"), dict):
            out["calibration"] = merged["calibration"]
        if isinstance(obj.get("bands"), list):
            wl_map = {}
            for b in obj["bands"]:
                if not isinstance(b, dict):
                    continue
                nm = str(b.get("name") or b.get("id") or "")
                wl = _num(
                    b.get("center_wavelength")
                    or b.get("wavelength_um")
                    or b.get("wavelength")
                )
                if wl is not None and wl > 50:
                    wl /= 1000.0
                if nm and wl is not None:
                    wl_map[nm] = wl
            if wl_map:
                out["band_wavelengths"] = wl_map
        return out

    # Generic key = value (ASTER / GF / HJ / ZY / custom MTL-like text)
    kv: dict[str, str] = {}
    for line in text.splitlines():
        m = re.match(r"^\s*([A-Za-z0-9_:\-\. /]+)\s*[=:]\s*['\"]?([^'\"\r\n]+)", line)
        if m:
            kv[m.group(1).strip().upper()] = m.group(2).strip()
    if kv:
        out["format"] = "generic_kv"
        for key in ("SENSOR_ID", "SENSOR", "PLATFORM_ID", "SATELLITE", "SPACECRAFT_ID"):
            if kv.get(key):
                out["sensor_hint"] = kv[key]
                break
        for key in ("SUN_ELEVATION", "SUN_ELEVATION_ANGLE", "ILLUMINATION_ELEVATION"):
            if _num(kv.get(key)) is not None:
                out["sza_deg"] = 90.0 - float(kv[key])
                break
        if "sza_deg" not in out:
            for key in ("SUN_ZENITH_ANGLE", "SUN_ZENITH"):
                if _num(kv.get(key)) is not None:
                    out["sza_deg"] = float(kv[key])
                    break
        for key in ("SUN_AZIMUTH", "ILLUMINATION_AZIMUTH"):
            if _num(kv.get(key)) is not None:
                out["solar_azimuth_deg"] = float(kv[key])
                break
        for key in (
            "DATE_ACQUIRED",
            "ACQUISITION_DATE",
            "PRODUCT_DATE",
            "SENSING_DATE",
        ):
            if kv.get(key):
                out["date"] = kv[key]
                break
        for key in ("SCENE_CENTER_TIME", "ACQUISITION_TIME", "SENSING_TIME"):
            if kv.get(key):
                out["time"] = kv[key]
                break
        for key in ("PRODUCT_LEVEL", "PROCESSING_LEVEL", "LEVEL"):
            if kv.get(key):
                out["product_level"] = kv[key]
                break
        wl_map = {}
        for k, v in kv.items():
            if "WAVELENGTH" in k or re.search(r"^BAND\d+_WL", k):
                wl = _num(v)
                if wl is not None and wl > 50:
                    wl /= 1000.0
                if wl is not None and 0.28 <= wl <= 25.0:
                    wl_map[k] = wl
        if wl_map:
            out["band_wavelengths"] = wl_map
    return out


def read_any_metadata(path: str) -> dict:
    """Read any supported metadata file into the normalized dict."""
    if not path or not os.path.isfile(path):
        return {}
    low = path.lower()
    if low.endswith(".mtl.txt") or low.endswith(".mtl"):
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return rc.parse_landsat_mtl(fh.read())
    if "mtd_msil" in os.path.basename(low) and low.endswith(".xml"):
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return rc.parse_sentinel2_xml(fh.read())
    return parse_generic_metadata(path)


def detect_modality(
    paths: Sequence[str],
    headers: Sequence[dict] | None = None,
    cfg: dict | None = None,
    meta: dict | None = None,
) -> tuple[str, str]:
    """Detect optical / hyperspectral / thermal / SAR modality with evidence."""
    cfg = cfg or {}
    if cfg.get("modality") in ("optical", "hyperspectral", "thermal", "sar"):
        return cfg["modality"], "preset:" + cfg.get("name", "unknown")
    text = " ".join(os.path.basename(str(p)).lower() for p in (paths or []))
    for m in (meta or {}).values():
        if isinstance(m, str):
            text += " " + m.lower()
    if any(
        k in text
        for k in (
            "sentinel-1",
            "s1a_",
            "s1b_",
            "radarsat",
            "terrasar",
            "cosmo-skymed",
            "capella",
            "iceye",
            "_vv.",
            "_vh.",
            "_hh.",
            "_hv.",
            "grd",
            "slc",
            "sar_",
            "backscatter",
        )
    ):
        return "sar", "filename:sar"
    wl = [
        float(b["wavelength_um"])
        for b in cfg.get("bands", [])
        if not b.get("is_pan") and b.get("wavelength_um") is not None
    ]
    if headers and len(headers) >= 20:
        return "hyperspectral", "band_count:{}".format(len(headers))
    if len(wl) >= 20:
        return "hyperspectral", "preset:{}bands".format(len(wl))
    hs = [h for h in (headers or []) if h.get("count", 1) > 20]
    if hs:
        return "hyperspectral", "multiband_file:{}".format(hs[0]["count"])
    if len(paths) >= 20 and (
        not headers or all(h.get("count", 1) == 1 for h in headers)
    ):
        return "hyperspectral", "band_files:{}".format(len(paths))
    # Explicit thermal markers always win (e.g. Landsat TIRS / LST products).
    if any(k in text for k in ("thermal", "tirs", "lst_", "brightness_temp")):
        return "thermal", "filename:thermal"
    # An explicit VNIR/SWIR optical preset takes precedence over ambiguous
    # B10/B11 filename heuristics: Sentinel-2 B10/B11 are cirrus/SWIR
    # (1.375/2.19 um), not Landsat TIRS thermal bands.
    if wl and sum(1 for w in wl if w < 3.0) > len(wl) / 2:
        return "optical", "preset:optical_wavelengths"
    optical_markers = (
        "sentinel-2",
        "s2a_",
        "s2b_",
        "msi",
        "l1c_",
        "l2a_",
        "_b04",
        "_b4.",
        "_b4_",
        "_b03",
        "_b3.",
        "_b3_",
        "_b02",
        "_b2.",
        "_b2_",
        "oli",
        "gfen",
        "zy3",
        "hj",
    )
    if any(k in text for k in ("b10.tif", "b11.tif")):
        if not any(k in text for k in optical_markers):
            return "thermal", "filename:thermal"
    if wl and sum(1 for w in wl if w > 3.0) > len(wl) / 2:
        return "thermal", "preset:thermal_wavelengths"
    return "optical", "default:optical"


def resolve_scene_profile(
    source: str,
    paths: Sequence[str],
    headers: Sequence[dict],
    meta: dict,
    cfg: dict,
    detected_sensor: str,
    modality: str = "optical",
) -> dict:
    """Combine all evidence into a single normalized band / radiometry profile.

    Returns ``band_names``, ``wavelengths_um``, ``calibration``,
    ``quantification``, ``modality``, ``esun`` and ``evidence``.
    """
    band_names: list[str] = []
    wavelengths: list[float] = []
    calibration: dict[str, dict] = {}
    quantification = meta.get("quantification") or cfg.get("quantification")
    esun: list[float | None] = []
    evidence: list[str] = []

    # 1. Official metadata wavelength table
    band_wl = meta.get("band_wavelengths") or {}
    if band_wl:
        evidence.append("metadata:wavelength_table")

    # 2. GDAL tags across all files (for multi-band files, expand each layer)
    gdal_wl: list[float] = []
    gdal_names: list[str] = []
    gdal_esun: list[float | None] = []
    gdal_gain: list[float | None] = []
    gdal_offset: list[float | None] = []
    for p in paths:
        tags = gdal_band_tags(p)
        n = tags["wavelengths_um"] or []
        for i in range(max(1, len(n))):
            gdal_wl.append(n[i] if i < len(n) else None)
            gdal_names.append(
                tags["band_names"][i] if i < len(tags["band_names"]) else ""
            )
            gdal_esun.append(
                tags["solar_irradiance"][i]
                if i < len(tags["solar_irradiance"])
                else None
            )
            gdal_gain.append(tags["gain"][i] if i < len(tags["gain"]) else None)
            gdal_offset.append(tags["offset"][i] if i < len(tags["offset"]) else None)
    if any(w is not None for w in gdal_wl):
        evidence.append("gdal:wavelength_tags")

    # 3. ENVI HDR co-located with a single file
    if not any(w is not None for w in gdal_wl) and len(paths) == 1:
        hdr = os.path.splitext(paths[0])[0] + ".hdr"
        if os.path.isfile(hdr):
            h = parse_envi_header(hdr)
            wl_h = h.get("wavelengths_um") or []
            if wl_h:
                gdal_wl = list(wl_h)
                gdal_names = ["B{}".format(i + 1) for i in range(len(wl_h))]
                gdal_esun = [None] * len(wl_h)
                if h.get("quantification"):
                    quantification = quantification or h["quantification"]
                evidence.append("envi_hdr:wavelengths")

    # 4. Preset band table (authoritative when sensor matched)
    preset_bands = [b for b in cfg.get("bands", []) if not b.get("is_pan")]
    if detected_sensor != "generic" and preset_bands:
        band_names = [b["name"] for b in preset_bands]
        wavelengths = [float(b["wavelength_um"]) for b in preset_bands]
        esun = [b.get("solar_irradiance") for b in preset_bands]
        evidence.append("preset:" + detected_sensor)
    elif len(gdal_wl) == len(paths) and all(w is not None for w in gdal_wl):
        wavelengths = [float(w) for w in gdal_wl]
        band_names = [n or "B{}".format(i + 1) for i, n in enumerate(gdal_names)]
        esun = gdal_esun
    elif band_wl:
        for i, p in enumerate(paths):
            stem = os.path.splitext(os.path.basename(p))[0]
            nm = next(
                (k for k in band_wl if k.lower() in stem.lower()), "B{}".format(i + 1)
            )
            band_names.append(nm)
            wavelengths.append(float(band_wl[nm]))
            esun.append(None)
    else:
        # Fallback: role-based / index-based wavelengths assigned by caller
        return {
            "band_names": [],
            "wavelengths_um": [],
            "calibration": calibration,
            "quantification": quantification,
            "modality": modality,
            "esun": [],
            "evidence": evidence,
        }

    # Override preset wavelengths with explicit GDAL / metadata wavelengths when
    # the counts align (vendor GeoTIFF tags are more specific than nominal values).
    if len(gdal_wl) == len(wavelengths) and all(w is not None for w in gdal_wl):
        if any(abs(float(a) - float(b)) > 0.005 for a, b in zip(wavelengths, gdal_wl)):
            wavelengths = [float(w) for w in gdal_wl]
            evidence.append("gdal:wavelength_override")
        if any(e is not None for e in gdal_esun):
            esun = [g if g is not None else e for g, e in zip(gdal_esun, esun)]
            evidence.append("gdal:solar_irradiance")

    # Official radiometric coefficients
    cal = meta.get("calibration") or {}
    if isinstance(cal, dict):
        for bname, entry in cal.items():
            if isinstance(entry, dict):
                calibration[str(bname)] = dict(entry)
        if calibration:
            evidence.append("metadata:calibration")
    for i, bname in enumerate(band_names):
        if bname in calibration:
            continue
        if i < len(gdal_gain):
            gain, offset = gdal_gain[i], gdal_offset[i]
            if gain is not None or offset is not None:
                mode = "reflectance" if gain is not None and gain < 0.01 else "radiance"
                calibration[bname] = {
                    "gain": gain if gain is not None else 1.0,
                    "offset": offset if offset is not None else 0.0,
                    "mode": mode,
                }
                evidence.append("gdal:calibration")

    return {
        "band_names": band_names,
        "wavelengths_um": wavelengths,
        "calibration": calibration,
        "quantification": quantification,
        "modality": modality,
        "esun": esun,
        "evidence": evidence,
    }
