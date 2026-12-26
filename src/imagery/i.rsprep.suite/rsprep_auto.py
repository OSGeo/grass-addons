############################################################################
#
# LIBRARY:       rsprep_auto.py (shared library)
# AUTHOR(S):    LanQi
# ORGANIZATION: School of Gannan Normal University
# ADVISOR:      Associate Professor Wang Dehui from Gannan Normal University
# PURPOSE:      Automatic scene discovery, sensor detection and adaptive configuration.
# VERSION:      1.0.0
# COPYRIGHT:    (C) 2026 LanQi (School of Gannan Normal University）
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
# LICENSE:      GPL-2.0-or-later (see LICENSE)
#
############################################################################
"""Automatic scene discovery, sensor detection and adaptive configuration.

This module is pure Python (no grass.script dependency) so the zero-touch
ingest logic can be unit-tested without a GRASS session. It turns arbitrary
user-supplied data (a directory, a multi-band GeoTIFF, a list of single-band
files, or existing GRASS map names) into a fully resolved scene description
and a per-scene sensor configuration consumed directly by ``i.rsprep.suite``
and its internal libraries.

Design goals:
    * Low data barrier: the caller only provides ``input`` (data path) and
      ``output`` (result location); everything else is inferred.
    * Broad coverage: official metadata (MTL/XML/JSON), filename conventions,
      GDAL band descriptions and wavelength tags are all used as evidence.
    * Graceful degradation: missing DEM / pan / RPC / QA / metadata never
      aborts the chain; each fallback is recorded with an explicit reason.
"""

from __future__ import annotations

import copy
import datetime as dt
import glob
import json
import math
import os
import re
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

try:
    import rasterio
except ImportError:  # pragma: no cover - optional for pure-metadata tests
    rasterio = None

from physac_core import load_sensor_config
import rsprep_core as rc
import rsprep_sources as rsrc

__all__ = [
    "RASTER_EXTS",
    "build_auto_plan",
    "build_scene_sensor_config",
    "detect_modality",
    "detect_product_level",
    "detect_sensor",
    "discover_scene",
    "estimate_plan_geometry",
    "looks_like_path",
    "map_bands_to_sensor",
    "raster_header",
    "split_groups",
    "write_sensor_config",
]

RASTER_EXTS = {
    ".tif",
    ".tiff",
    ".jp2",
    ".img",
    ".vrt",
    ".bsq",
    ".bil",
    ".bip",
    ".png",
    ".jpg",
    ".jpeg",
    ".dat",
    ".hdf",
    ".he5",
    ".h5",
    ".nc",
    ".gtiff",
}
RASTER_GLOBS = (
    "*.tif",
    "*.TIF",
    "*.tiff",
    "*.TIFF",
    "*.jp2",
    "*.JP2",
    "*.img",
    "*.IMG",
    "*.vrt",
    "*.VRT",
    "*.bsq",
    "*.BSQ",
    "*.hdf",
    "*.HDF",
    "*.he5",
    "*.nc",
)
METADATA_GLOBS = (
    "*_MTL.txt",
    "*MTL.txt",
    "MTD_MSIL1C.xml",
    "MTD_MSIL2A.xml",
    "*MTD_*.xml",
    "*metadata*.xml",
    "*metadata*.json",
    "*_meta.json",
    "*.mtl",
    "*.hdr",
    "*.HDR",
    "*metadata*.txt",
    "*.stac.json",
)
# Parent-directory lookup (for Sentinel-2 SAFE products) must only accept
# official scene metadata, never generated product JSONs such as *_scene_meta.json.
PARENT_METADATA_GLOBS = (
    "MTD_MSIL1C.xml",
    "MTD_MSIL2A.xml",
    "*MTD_*.xml",
    "*_MTL.txt",
    "*.mtl",
    "metadata.xml",
    "*_metadata.xml",
)
# Vendor metadata filename markers (higher priority than generated JSONs)
OFFICIAL_META_HINTS = ("MTL", "MTD_", "metadata", "metadata.json", ".hdr")
QA_HINTS = ("scl", "qa", "bqa", "fmask", "cfmask", "cloud", "quality", "mask")
DEM_HINTS = ("dem", "elevation", "srtm", "astergdem", "copdem", "gmted")
RPC_HINTS = ("rpc", "_rpc.txt", "rpc00b")
REF_HINTS = ("reference", "ref_", "ortho", "base_")
PAN_HINTS = ("_pan", "pan.tif", "pan_", "pan", "_p5", "_b8.", "_b8_", "pan_band")

# Default band centre wavelengths (um) for common optical band notations.
KNOWN_WAVELENGTHS = {
    "B1": 0.443,
    "B2": 0.490,
    "B3": 0.560,
    "B4": 0.665,
    "B5": 0.705,
    "B6": 0.740,
    "B7": 0.783,
    "B8": 0.842,
    "B8A": 0.865,
    "B9": 0.945,
    "B10": 1.375,
    "B11": 1.610,
    "B12": 2.190,
    "SR_B1": 0.482,
    "SR_B2": 0.561,
    "SR_B3": 0.655,
    "SR_B4": 0.865,
    "SR_B5": 1.609,
    "SR_B6": 2.201,
    "SR_B7": 2.201,
    "B1_TM": 0.485,
    "B2_TM": 0.569,
    "B3_TM": 0.660,
    "B4_TM": 0.840,
    "B5_TM": 1.676,
    "B7_TM": 2.235,
    "B1_ETM": 0.489,
    "B2_ETM": 0.572,
    "B3_ETM": 0.663,
    "B4_ETM": 0.836,
    "B5_ETM": 1.678,
    "B7_ETM": 2.206,
    "B8_ETM": 0.590,
    "P5": 0.590,
    "PAN": 0.590,
    "P": 0.590,
    "B": 0.640,
    "G": 0.560,
    "R": 0.665,
    "NIR": 0.842,
    "SWIR1": 1.610,
    "SWIR2": 2.190,
    "COASTAL": 0.443,
    "CIRRUS": 1.375,
    "WVP": 0.945,
    "B1_WFV": 0.485,
    "B2_WFV": 0.555,
    "B3_WFV": 0.660,
    "B4_WFV": 0.830,
    "B1_PMS": 0.450,
    "B2_PMS": 0.540,
    "B3_PMS": 0.660,
    "B4_PMS": 0.830,
    "VV": 0.0555,
    "VH": 0.0555,
    "HH": 0.0555,
    "HV": 0.0555,
    "TIR": 10.8,
    "TIRS": 10.8,
    "TIR1": 10.9,
    "TIR2": 12.0,
    "RED": 0.665,
    "GREEN": 0.560,
    "BLUE": 0.490,
}


def _populate_known_wavelengths() -> None:
    """Extend the band-name dictionary from every built-in sensor preset."""
    cfg_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config")
    for p in glob.glob(os.path.join(cfg_dir, "*.json")):
        try:
            with open(p, "r", encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            continue
        for b in d.get("bands", []):
            nm, wl = str(b.get("name", "")), b.get("wavelength_um")
            if not nm or wl is None:
                continue
            # Bare B1..B12 notations are ambiguous across Sentinel/Landsat/GF/
            # hyperspectral presets; keep the curated default and only import
            # unambiguous prefixed tokens (SR_B1, Oa01, B1_TM, M1, C1, ...).
            if re.fullmatch(r"B\d{1,3}[a-z]?", nm, re.IGNORECASE):
                continue
            KNOWN_WAVELENGTHS.setdefault(nm, float(wl))
            KNOWN_WAVELENGTHS.setdefault(nm.upper(), float(wl))
            m = re.fullmatch(r"([A-Za-z]+)0+(\d+)", nm)
            if m:
                KNOWN_WAVELENGTHS.setdefault(m.group(1) + m.group(2), float(wl))


_populate_known_wavelengths()

# Spectral role keywords for arbitrary / unknown sensors (case-insensitive).
ROLE_WAVELENGTHS = (
    ("coastal", 0.443),
    ("ultrablue", 0.425),
    ("aerosol", 0.443),
    ("wvp", 0.945),
    ("water_vapor", 0.945),
    ("watervapor", 0.945),
    ("cirrus", 1.375),
    ("blue", 0.490),
    ("green", 0.560),
    ("yellow", 0.590),
    ("rededge", 0.705),
    ("red_edge", 0.705),
    ("red", 0.665),
    ("nir2", 0.865),
    ("nir1", 0.842),
    ("nir", 0.842),
    ("swir3", 2.260),
    ("swir2", 2.190),
    ("swir1", 1.610),
    ("swir", 1.610),
    ("tir", 10.8),
    ("thermal", 10.8),
    ("pan", 0.590),
    ("vv", 0.0555),
    ("vh", 0.0555),
    ("hh", 0.0555),
    ("hv", 0.0555),
)


def looks_like_path(value: str) -> bool:
    """Return True when a pipeline input token refers to a filesystem path."""
    v = str(value or "").strip()
    if not v:
        return False
    low = v.lower().replace("\\", "/")
    if os.path.isdir(v) or os.path.isfile(v):
        return True
    if "/" in low or low.startswith((".", "c:", "d:", "e:", "f:")):
        return True
    return os.path.splitext(low)[1] in RASTER_EXTS


def split_groups(value: str) -> list[list[str]]:
    """Split semicolon-separated scene groups into lists of tokens."""
    return [
        [t.strip() for t in group.replace(",", " ").split() if t.strip()]
        for group in str(value or "").split(";")
        if group.strip()
    ]


def _glob_dir(directory: str, patterns: Sequence[str]) -> list[str]:
    found = []
    for pat in patterns:
        found.extend(glob.glob(os.path.join(directory, pat)))
    return sorted(set(os.path.normpath(p) for p in found if os.path.isfile(p)))


def _stem_low(path: str) -> str:
    return os.path.splitext(os.path.basename(path))[0].lower()


def _read_simple_metadata(path: str) -> dict:
    """Parse any supported metadata file into a normalized dict."""
    return rsrc.read_any_metadata(path)


def _meta_priority(path: str) -> int:
    low = os.path.basename(path).lower()
    if "mtl" in low or "mtd_" in low:
        return 0
    if any(h.lower() in low for h in OFFICIAL_META_HINTS):
        return 1
    return 2


_DISCOVERY_CACHE: dict[str, dict] = {}
_DISCOVERY_CACHE_MAX = 16


def discover_scene(source: str) -> dict:
    """Discover rasters, metadata and ancillary files for one scene.

    ``source`` may be a directory, one multi-band file, a whitespace/comma
    separated set of band files, or existing GRASS raster map names.
    Results are memoized (returned as deep copies so callers may safely mutate
    them) because the suite calls discovery multiple times for the same source.
    """
    raw = str(source or "").strip()
    hit = _DISCOVERY_CACHE.get(raw)
    if hit is not None:
        return copy.deepcopy(hit)
    if os.path.isdir(raw) or os.path.isfile(raw):
        tokens = [raw]
    else:
        tokens = [t.strip() for t in raw.replace(",", " ").split() if t.strip()]
    result: dict[str, object] = {
        "source": source,
        "kind": "grass_maps",
        "paths": [],
        "maps": [],
        "metadata": None,
        "qa_band": None,
        "qa_type": "none",
        "pan": None,
        "dem": None,
        "rpc": None,
        "reference": None,
        "wavelengths_file": None,
        "ignored_layers": [],
        "discovered": {},
    }
    if not tokens:
        return result

    def _cache_and_return(r: dict) -> dict:
        if raw:
            if len(_DISCOVERY_CACHE) >= _DISCOVERY_CACHE_MAX:
                _DISCOVERY_CACHE.pop(next(iter(_DISCOVERY_CACHE)))
            _DISCOVERY_CACHE[raw] = copy.deepcopy(r)
        return r

    # Single directory -> full automatic discovery
    if len(tokens) == 1 and os.path.isdir(tokens[0]):
        root = tokens[0]
        result["kind"] = "directory"
        rasters = _glob_dir(root, RASTER_GLOBS)
        metas = _glob_dir(root, METADATA_GLOBS)
        # Prefer official product metadata over generated scene JSONs
        metas.sort(key=lambda p: (_meta_priority(p), p))
        result["metadata"] = metas[0] if metas else None
        # Sentinel-2 SAFE products store MTD_MSIL1C.xml above IMG_DATA;
        # look up to two parent directories when no metadata is co-located.
        if result["metadata"] is None:
            parent = os.path.dirname(os.path.abspath(root))
            for _ in range(2):
                found = _glob_dir(parent, PARENT_METADATA_GLOBS)
                found.sort(key=lambda p: (_meta_priority(p), p))
                if found:
                    result["metadata"] = found[0]
                    break
                parent = os.path.dirname(parent)
        aux = [p for p in rasters if p != result["metadata"]]

        def pick(hints: Sequence[str], exclude: Sequence[str] = ()) -> str | None:
            for p in aux:
                s = _stem_low(p)
                if any(h in s for h in hints) and not any(e in s for e in exclude):
                    return p
            return None

        result["qa_band"] = pick(QA_HINTS)
        if result["qa_band"]:
            s = _stem_low(result["qa_band"])
            result["qa_type"] = (
                "cfmask" if ("bqa" in s or "cfmask" in s or "fmask" in s) else "scl"
            )
        result["dem"] = pick(DEM_HINTS)
        result["rpc"] = pick(RPC_HINTS)
        result["reference"] = pick(REF_HINTS)
        # A pan band is a raster whose stem looks like a panchromatic band.
        result["pan"] = pick(PAN_HINTS, exclude=QA_HINTS + DEM_HINTS)
        band_files = [
            p
            for p in aux
            if p
            not in (
                result["qa_band"],
                result["dem"],
                result["rpc"],
                result["reference"],
                result["pan"],
            )
        ]
        band_files, ignored = _select_band_layers(band_files)
        result["paths"] = band_files
        result["ignored_layers"] = ignored
        result["discovered"] = {
            "metadata": result["metadata"],
            "qa_band": result["qa_band"],
            "pan": result["pan"],
            "dem": result["dem"],
            "rpc": result["rpc"],
            "reference": result["reference"],
            "ignored_layers": ignored,
        }
        return result

    # File paths or a mixture of paths and GRASS map names
    paths = [t for t in tokens if looks_like_path(t)]
    if paths:
        result["kind"] = "files"
        result["paths"] = paths
        pdir = os.path.dirname(os.path.abspath(paths[0]))
        # Only auto-discover siblings when a single file (or all files in one dir)
        # is supplied; otherwise the caller explicitly chose the band files.
        if len(paths) == 1:
            for p in _glob_dir(pdir, METADATA_GLOBS):
                if result["metadata"] is None or _meta_priority(p) < _meta_priority(
                    result["metadata"]
                ):
                    result["metadata"] = p
            for p in _glob_dir(pdir, RASTER_GLOBS):
                if p == paths[0]:
                    continue
                s = _stem_low(p)
                if any(h in s for h in DEM_HINTS) and result["dem"] is None:
                    result["dem"] = p
                elif any(h in s for h in RPC_HINTS) and result["rpc"] is None:
                    result["rpc"] = p
                elif any(h in s for h in QA_HINTS) and result["qa_band"] is None:
                    result["qa_band"] = p
                    result["qa_type"] = (
                        "cfmask" if ("bqa" in s or "cfmask" in s) else "scl"
                    )
                elif any(h in s for h in PAN_HINTS) and result["pan"] is None:
                    result["pan"] = p
        result["discovered"] = {
            "metadata": result["metadata"],
            "qa_band": result["qa_band"],
            "pan": result["pan"],
            "dem": result["dem"],
            "rpc": result["rpc"],
        }
        return _cache_and_return(result)

    result["maps"] = tokens
    return _cache_and_return(result)


def _band_token(path: str) -> str:
    """Extract a canonical band token from a filename or GDAL description.

    Handles Sentinel-2 (B02 -> B2), Landsat (SR_B4, B4_TM), GF/ZY/HJ
    (GF1_PMS1_B1, HJ1A_CCD1_B2), OLCI (Oa01), VIIRS (M1/I1), ASTER (B3N),
    ENVI/hyperspectral grids (B001 -> B1), and generic band_1 / ch1 notations.
    """
    s = _stem_low(path)
    pat = (
        r"(?:^|[^a-z0-9])(sr_)?"
        r"(b0*\d{1,3}[a-z]?|oa0*\d{1,2}|[mi]\d{1,2}|c\d[a-z]?|"
        r"swir\d|p5|pan|band_?\d{1,3}|ch(?:annel)?_?\d{1,3})"
        r"(?=$|[^a-z0-9])"
    )
    m = re.findall(pat, s)
    if m:
        prefix, core = m[-1]
        low = core.lower()
        if low.startswith("band") or low.startswith("ch"):
            digits = re.search(r"\d+", low)
            core = "B" + (digits.group(0).lstrip("0") if digits else "1")
        elif low.startswith("b0"):
            tail = low[1:]
            letters = "".join(ch for ch in tail if ch.isalpha())
            digits = "".join(ch for ch in tail if ch.isdigit()).lstrip("0")
            core = "B" + (digits or "0") + letters
        elif low.startswith("oa"):
            digits = re.search(r"\d+", low)
            core = "Oa" + (digits.group(0).zfill(2) if digits else "01")
        elif low.startswith("pan"):
            core = "PAN"
        if not core.startswith("Oa"):
            core = core.upper()
        return (prefix or "") + core
    return ""


_RAW_PREFIXES = ("dn", "raw", "l1c", "l1", "toa", "sr_b", "b", "band")
_AVOID_TOKENS = (
    "surf_true",
    "true",
    "ground_truth",
    "ref",
    "boa",
    "surf",
    "surface",
    "corrected",
    "qa",
    "mask",
    "cloud",
    "shadow",
    "snow",
    "aot",
    "wvp",
    "wv",
    "incidence",
    "slope",
    "aspect",
    "ndvi",
    "shade",
    "filtered",
    "clean",
)


def _band_layer_score(path: str) -> tuple[int, int]:
    """Rank multiple rasters for the same band (prefer raw DN over derived maps)."""
    s = _stem_low(path)
    if any(t in s for t in _AVOID_TOKENS):
        return (-10, -len(s))
    prefix = s.split("_")[0]
    for i, p in enumerate(_RAW_PREFIXES):
        if prefix == p or s.startswith(p + "_"):
            return (len(_RAW_PREFIXES) - i, -len(s))
    return (0, -len(s))


def _select_band_layers(files: Sequence[str]) -> tuple[list[str], list[str]]:
    """Deduplicate band layers when a directory holds multiple product levels."""
    groups: dict[str, list[str]] = {}
    for p in files:
        groups.setdefault(_band_token(p).lower() or _stem_low(p), []).append(p)
    if not any(len(v) > 1 for v in groups.values()):
        return list(files), []
    # Count dominant prefix among all groups to keep a consistent product layer
    prefix_counts: dict[str, int] = {}
    for paths in groups.values():
        for p in paths:
            if _band_layer_score(p)[0] > 0:
                key = _stem_low(p).split("_")[0]
                prefix_counts[key] = prefix_counts.get(key, 0) + 1
    dominant = max(prefix_counts, key=prefix_counts.get) if prefix_counts else None
    chosen, ignored = [], []
    for paths in groups.values():

        def score(p):
            s, neg_len = _band_layer_score(p)
            bonus = (
                20
                if dominant and _stem_low(p).split("_")[0] == dominant and s > 0
                else 0
            )
            return (s + bonus, neg_len)

        paths_sorted = sorted(paths, key=score, reverse=True)
        chosen.append(paths_sorted[0])
        ignored.extend(paths_sorted[1:])
    return sorted(chosen), sorted(ignored)


def raster_header(path: str) -> dict:
    """Read lightweight raster metadata (band count, descriptions, resolution)."""
    info: dict[str, object] = {
        "path": path,
        "count": 1,
        "descriptions": [],
        "width": 0,
        "height": 0,
        "crs": None,
        "res": None,
        "dtype": None,
        "nodata": None,
        "tags": {},
        "sample_max": None,
        "sample_p99": None,
        "bounds": None,
    }
    if rasterio is None or not os.path.isfile(path):
        return info
    try:
        with rasterio.open(path) as src:
            info["count"] = src.count
            info["descriptions"] = [d or "" for d in src.descriptions]
            info["width"], info["height"] = src.width, src.height
            info["crs"] = str(src.crs) if src.crs else None
            info["bounds"] = tuple(float(v) for v in src.bounds)
            info["res"] = tuple(float(r) for r in src.res)
            info["dtype"] = str(src.dtypes[0]) if src.dtypes else None
            info["nodata"] = src.nodata
            try:
                tags = dict(src.tags() or {})
                for i in range(1, src.count + 1):
                    for k, v in (src.tags(i) or {}).items():
                        if k not in tags:
                            tags[k] = v
                info["tags"] = tags
            except Exception:
                info["tags"] = {}
            try:
                sample = src.read(out_shape=(min(16, src.height), min(16, src.width)))
                finite = sample[np.isfinite(sample)]
                if finite.size:
                    info["sample_max"] = float(np.max(finite))
                    info["sample_p99"] = float(np.percentile(finite, 99))
            except Exception:
                pass
    except Exception:
        pass
    return info


def _wavelength_from_text(text: str) -> float | None:
    """Extract a wavelength in um from a band description or GDAL tag."""
    m = re.search(
        r"(?:^|[^0-9])(0\.[3-9][0-9]|1\.[0-9][0-9]|2\.[0-4][0-9])\s*(?:um|µm|μm)?(?=$|[^0-9])",
        text.lower(),
    )
    if m:
        return float(m.group(1))
    m = re.search(
        r"(?:^|[^0-9])([3-9][0-9]{2}|1[0-9]{3}|2[0-4][0-9]{2})\s*(?:nm)?(?=$|[^0-9])",
        text.lower(),
    )
    if m:
        val = float(m.group(1)) / 1000.0
        if 0.3 <= val <= 2.5:
            return val
    return None


def _detect_sensor_impl(
    paths: Sequence[str],
    metadata: str | None = None,
    meta: dict | None = None,
    *,
    controlled: bool = False,
) -> tuple[str, float, str]:
    """Identify the sensor preset from metadata, filenames and band tokens.

    Returns ``(sensor_name, confidence, evidence)``.
    """

    def _alias(value: str) -> str | None:
        return rsrc.alias_to_preset(value, controlled=controlled)

    if meta is None and metadata:
        meta = _read_simple_metadata(metadata)
    meta = meta or {}
    names = [os.path.basename(str(p)).lower() for p in paths]
    if metadata:
        names.append(os.path.basename(metadata).lower())
    text = " ".join(names)

    if "msil2a" in text or "mtd_msil2a" in text or "sentinel2_l2a" in text:
        return "sentinel2_l2a", 0.95, "filename:sentinel2_l2a"

    # 1. Official metadata sensor/platform field
    if meta:
        hint = meta.get("sensor") or meta.get("sensor_hint")
        if hint:
            preset = _alias(str(hint))
            if preset:
                return (
                    preset,
                    0.99,
                    "metadata:{}".format(os.path.basename(metadata or "")),
                )

    # 2. Satellite / sensor alias catalogue (49 controlled presets, 386 aliases)
    for name in names:
        preset = _alias(name)
        if preset and preset not in ("generic_rgb", "generic_thermal", "generic_sar"):
            return preset, 0.94, "filename:alias:" + preset
    # Chinese / English description embedded in metadata text
    for hint in (
        meta.get("sensor_hint"),
        meta.get("description"),
        meta.get("scene_id"),
    ):
        if hint:
            preset = _alias(str(hint))
            if preset and preset not in (
                "generic_rgb",
                "generic_thermal",
                "generic_sar",
            ):
                return preset, 0.90, "metadata:alias:" + preset

    if "s2a_" in text or "s2b_" in text or "msil" in text or "mtd_msil" in text:
        return "sentinel2_msi", 0.95, "filename:sentinel2"
    if re.search(r"t[0-9]{2}[a-z]{3}", text):
        return "sentinel2_msi", 0.85, "filename:sentinel2_tile"
    if re.search(r"l[cte]0[5-9]_", text) or "landsat" in text:
        if re.search(r"l[ct]09_|oli-2|landsat[_-]?9", text):
            return "landsat9_oli", 0.95, "filename:landsat9"
        if re.search(r"l[ct]08_|oli|landsat[_-]?8", text):
            return "landsat8_oli", 0.95, "filename:landsat8"
        if re.search(r"le07_|etm|landsat[_-]?7", text):
            return "landsat7_etm", 0.95, "filename:landsat7"
        if re.search(r"lt05_|tm|landsat[_-]?5", text):
            return "landsat5_tm", 0.95, "filename:landsat5"
        if re.search(r"lt04_|landsat[_-]?4", text):
            return "landsat4_tm", 0.95, "filename:landsat4"
    if "gf1" in text or "gf-1" in text:
        return "gfen1_wfv" if "wfv" in text else "gfen1_pms", 0.95, "filename:gf1"
    if "gf2" in text or "gf-2" in text:
        return "gfen2_pms", 0.95, "filename:gf2"
    if "zy3" in text or "zy-3" in text or "cbers" in text:
        return "zy3_mux", 0.90, "filename:zy3"
    if "wv2" in text or "worldview" in text or "wv3" in text:
        return "worldview2", 0.90, "filename:worldview"
    if "planetscope" in text or "psb_" in text or "dove" in text:
        return "planetscope", 0.90, "filename:planetscope"
    if "spot" in text:
        return "spot7", 0.85, "filename:spot"
    if "ast" in text and "_l1" in text:
        return "aster_terra", 0.80, "filename:aster"
    if "myd09" in text or "aqua" in text:
        return "modis_aqua", 0.90, "filename:modis_aqua"
    if "mod09" in text or "modis" in text:
        return "modis_terra", 0.90, "filename:modis"

    tokens = [_band_token(p).lower() for p in paths]
    tokens = [t for t in tokens if t]
    if any(t.startswith("oa") for t in tokens):
        return "sentinel3_olci", 0.85, "bandset:sentinel3_olci"
    nums = [
        int(m.group(1))
        for t in tokens
        for m in [re.fullmatch(r"b(\d{1,3})[a-z]?", t)]
        if m
    ]
    if nums and max(nums) > 12:
        # Extended numeric band grids (B001..B200) are imaging spectrometers,
        # never Sentinel-2 / Landsat even if B10 happens to be present.
        return "generic", 0.35, "bandset:hyperspectral_or_extended"
    if "b8a" in tokens or "b10" in tokens:
        return "sentinel2_msi", 0.85, "bandset:sentinel2"
    if "sr_b" in text or ("b9" in tokens and "b8" in tokens and "b4" in tokens):
        return "landsat8_oli", 0.80, "bandset:landsat8"
    if "b7" in tokens and "b8" in tokens and "b6" not in tokens:
        return "landsat7_etm", 0.75, "bandset:landsat7"
    if "b7" in tokens and "b5" in tokens and "b6" not in tokens and "b8" not in tokens:
        return "landsat5_tm", 0.75, "bandset:landsat5"
    if "p5" in tokens and len(set(tokens)) == 5:
        return "gfen2_pms", 0.80, "bandset:gf2"
    return "generic", 0.30, "fallback:generic"


def detect_sensor(
    paths: Sequence[str],
    metadata: str | None = None,
    meta: dict | None = None,
    *,
    controlled: bool = False,
) -> tuple[str, float, str]:
    """Identify the sensor preset, optionally enforcing the controlled scope.

    In controlled mode (used by the runtime preprocessing chain), a specific
    preset outside :data:`rsprep_sources.SOURCE_SCOPE` is degraded to
    ``generic`` with an explicit evidence tag rather than silently applying an
    out-of-scope radiative-transfer configuration.
    """
    sensor, conf, ev = _detect_sensor_impl(paths, metadata, meta, controlled=controlled)
    if controlled and not rsrc.is_in_controlled_scope(sensor):
        return "generic", round(conf * 0.5, 2), ev + "|outside_controlled_source_scope"
    return sensor, conf, ev


def map_bands_to_sensor(paths: Sequence[str], cfg: dict) -> dict:
    """Match file paths to sensor optical/panchromatic bands by name or order.

    Band subsets are supported: any sensor optical band without a matching
    file is simply omitted, and the returned ``wavelengths`` always match the
    returned ``ordered_paths`` one-to-one.
    """
    all_bands = cfg.get("bands", [])
    optical = [b for b in all_bands if not b.get("is_pan", False)]
    pan_bands = [b for b in all_bands if b.get("is_pan", False)]
    by_name = {b["name"].lower(): b for b in all_bands}
    candidates = list(paths)
    used = set()
    assigned: dict[str, str] = {}

    # Pass 1: canonical band token (B4, B8A, SR_B4, P5, ...)
    for path in candidates:
        tok = _band_token(path).lower()
        if tok in by_name and tok not in assigned:
            assigned[tok] = path
            used.add(path)
    # Pass 2: GDAL band descriptions / filename with exact band name
    for path in candidates:
        if path in used:
            continue
        desc = " ".join(raster_header(path).get("descriptions", []))
        hay = (_stem_low(path) + " " + desc).lower()
        for b in all_bands:
            nm = b["name"].lower()
            if nm in assigned:
                continue
            if re.search(r"(?:^|[^a-z0-9])" + re.escape(nm) + r"(?=$|[^a-z0-9])", hay):
                assigned[nm] = path
                used.add(path)
                break
    # Pass 3: positional fallback for remaining files and remaining bands
    remaining_files = [p for p in candidates if p not in used]
    remaining_bands = [
        b["name"].lower() for b in all_bands if b["name"].lower() not in assigned
    ]
    for path, name in zip(remaining_files, remaining_bands):
        assigned[name] = path
        used.add(path)

    ordered, names, wavelengths, assumed, warnings = [], [], [], False, []
    for b in optical:
        nm = b["name"].lower()
        if nm in assigned:
            ordered.append(assigned[nm])
            names.append(b["name"])
            wavelengths.append(float(b["wavelength_um"]))
        else:
            warnings.append(
                "missing optical band {} ({:.3f} um)".format(
                    b["name"], b["wavelength_um"]
                )
            )
    pan_path = None
    if pan_bands:
        pan_path = assigned.get(pan_bands[0]["name"].lower())

    # If nothing matched a known preset, derive spectral roles and wavelengths
    # from GDAL tags, filenames or role keywords, then order by wavelength.
    if not ordered:
        hdr_wl = []
        if candidates:
            hdr_path = os.path.splitext(candidates[0])[0] + ".hdr"
            if os.path.isfile(hdr_path):
                hdr_wl = rsrc.parse_envi_header(hdr_path).get("wavelengths_um") or []
        use_hdr = len(hdr_wl) == len(candidates)
        roles = []
        for idx, path in enumerate(list(candidates)):
            tok = _band_token(path)
            hdr = raster_header(path)
            desc = " ".join(hdr.get("descriptions", []))
            tags = hdr.get("tags", {}) or {}
            hay = (_stem_low(path) + " " + desc).lower()
            wl = float(hdr_wl[idx]) if use_hdr else None
            if wl is None:
                for tk in ("CENTRALWAVELENGTH", "CENTRAL_WAVELENGTH", "WAVELENGTH"):
                    if tags.get(tk):
                        wl = rc._num(tags[tk])
                        if wl is not None and wl > 50:
                            wl /= 1000.0
                        break
            if wl is None:
                wl = _wavelength_from_text(desc) or _wavelength_from_text(
                    _stem_low(path)
                )
            role = None
            if wl is None:
                for key, w in ROLE_WAVELENGTHS:
                    if re.search(
                        r"(?:^|[^a-z0-9])" + re.escape(key) + r"(?=$|[^a-z0-9])", hay
                    ):
                        role, wl = key, w
                        break
            if wl is None and tok.upper() in KNOWN_WAVELENGTHS:
                wl = KNOWN_WAVELENGTHS[tok.upper()]
            if wl is None:
                wl = 0.45 + idx * (1.75 / max(len(candidates) - 1, 1))
                assumed = True
            roles.append((path, tok.upper() or "B{}".format(idx + 1), float(wl), role))
        pan_roles = [
            r for r in roles if r[3] == "pan" or r[1].upper() in ("PAN", "P5", "P")
        ]
        if pan_roles and len(roles) > len(pan_roles):
            pan_path = pan_roles[0][0]
            roles = [r for r in roles if r is not pan_roles[0]]
        roles.sort(key=lambda r: r[2])
        ordered = [r[0] for r in roles]
        names = [r[1] for r in roles]
        wavelengths = [r[2] for r in roles]
        if assumed:
            warnings.append(
                "band wavelengths assumed from band index; supply wavelengths for best accuracy"
            )
        wv_abs = next((w for w in wavelengths if abs(w - 0.945) < 0.04), None)
        wv_win = next((w for w in wavelengths if abs(w - 0.865) < 0.04), None) or next(
            (w for w in wavelengths if 0.80 <= w <= 0.89), None
        )
        cirrus = next((w for w in wavelengths if abs(w - 1.375) < 0.02), None)
        modality = (
            "hyperspectral"
            if len(wavelengths) >= 20
            else "thermal"
            if sum(1 for w in wavelengths if w > 3.0) > len(wavelengths) / 2
            else "optical"
        )
        cfg = {
            "name": "generic",
            "modality": modality,
            "bands": [
                {"name": n, "wavelength_um": w} for n, w in zip(names, wavelengths)
            ],
            "sensor_altitude_m": 705000.0,
            "pixel_size_m": 30.0,
            "quantification": None,
            "saturation_dn": 65535.0,
            "wv_capable": bool(wv_abs is not None and wv_win is not None),
            "wv_absorption_um": wv_abs,
            "wv_windows_um": [wv_win, wv_win] if wv_win is not None else [],
            "cirrus_um": cirrus,
        }
    else:
        # Deduplicate names when multiple files map to the same logical band
        seen = set()
        uniq_names, uniq_wl, uniq_paths = [], [], []
        for p, n, w in zip(ordered, names, wavelengths):
            if n in seen:
                continue
            seen.add(n)
            uniq_names.append(n)
            uniq_wl.append(w)
            uniq_paths.append(p)
        ordered, names, wavelengths = uniq_paths, uniq_names, uniq_wl

    return {
        "paths": ordered,
        "band_names": names,
        "wavelengths": wavelengths,
        "pan": pan_path,
        "cfg": cfg,
        "assumed_wavelengths": assumed,
        "warnings": warnings,
        "unmatched": [p for p in candidates if p not in used],
    }


def build_scene_sensor_config(
    base_cfg: dict,
    band_names: Sequence[str],
    wavelengths: Sequence[float],
    pan_path: str | None = None,
    source_sensor: str = "generic",
    *,
    assumed_wavelengths: bool = False,
) -> dict:
    """Build a self-describing sensor config for exactly the available bands."""
    cfg = dict(base_cfg)
    cfg["name"] = "auto_" + str(source_sensor)
    cfg["source_sensor"] = source_sensor
    cfg["source"] = "auto-generated from detected scene bands"
    cfg["band_subset"] = list(band_names)
    cfg["assumed_wavelengths"] = bool(assumed_wavelengths)
    cfg["bands"] = [
        {"name": n, "wavelength_um": float(w)} for n, w in zip(band_names, wavelengths)
    ]
    by_wl = {b["name"]: float(b["wavelength_um"]) for b in base_cfg.get("bands", [])}
    for b in cfg["bands"]:
        nm = b["name"]
        if nm in by_wl:
            src = next(x for x in base_cfg["bands"] if x["name"] == nm)
            for key in ("solar_irradiance", "resolution_m", "is_pan"):
                if key in src:
                    b[key] = src[key]
    wl = [float(w) for w in wavelengths]
    cfg["optical_bands"] = list(band_names)
    cfg["pan_band"] = None
    if pan_path:
        pan_bands = [b for b in base_cfg.get("bands", []) if b.get("is_pan", False)]
        if pan_bands:
            pb = dict(pan_bands[0])
            cfg["bands"].append(pb)
            cfg["pan_band"] = pb["name"]
            cfg["pan_resolution_m"] = pb.get(
                "resolution_m", cfg.get("pan_resolution_m")
            )
    # Re-evaluate derived capabilities against the actual band set
    wv_abs = base_cfg.get("wv_absorption_um")
    cfg["wv_absorption_um"] = (
        wv_abs if wv_abs and any(abs(w - wv_abs) < 0.05 for w in wl) else None
    )
    wv_windows = base_cfg.get("wv_windows_um") or []
    has_windows = all(
        any(abs(w - float(t)) < 0.08 for w in wl) for t in wv_windows
    ) and bool(wv_windows)
    cfg["wv_capable"] = bool(cfg["wv_absorption_um"] and has_windows)
    cirrus = base_cfg.get("cirrus_um")
    cfg["cirrus_um"] = (
        cirrus if cirrus and any(abs(w - cirrus) < 0.02 for w in wl) else None
    )
    if not cfg["wv_capable"] and base_cfg.get("wv_absorption_um"):
        cfg["wv_note"] = (
            "Water-vapor absorption/window bands are absent from this subset; using climatological default."
        )
    return cfg


def write_sensor_config(cfg: dict, path: str) -> str:
    rc.save_scene_meta(cfg, path)
    return path


def detect_product_level(
    metadata: dict, paths: Sequence[str], headers: Sequence[dict] | None = None
) -> dict:
    """Infer product level and whether calibration / atmospheric steps are needed."""
    meta = metadata or {}
    text = " ".join(os.path.basename(p).lower() for p in paths)
    level = str(meta.get("product_level") or "").upper()
    if (
        "L2A" in level
        or "L2" in level
        or "BOA" in text
        or "l2a" in text
        or "sr_b" in text
    ):
        level = level or "L2A"
        return {
            "product_level": level,
            "needs_calibration": False,
            "needs_atmospheric": False,
            "reason": "surface-reflectance product (L2A/BOA/SR)",
            "boa_offset_applied": False,
        }
    quant = meta.get("quantification")
    high_dn = False
    for h in headers or []:
        if h.get("sample_p99") is not None and h["sample_p99"] > 1.5:
            high_dn = True
            break
    if quant and high_dn:
        return {
            "product_level": level or "L1C",
            "needs_calibration": True,
            "needs_atmospheric": True,
            "reason": "quantified DN with quantization={}".format(quant),
            "boa_offset_applied": False,
        }
    if (
        not high_dn
        and headers
        and any(h.get("sample_p99") is not None for h in headers)
    ):
        return {
            "product_level": level or "TOA",
            "needs_calibration": False,
            "needs_atmospheric": True,
            "reason": "values already in reflectance range [0,1]",
            "boa_offset_applied": False,
        }
    return {
        "product_level": level or "L1",
        "needs_calibration": True,
        "needs_atmospheric": True,
        "reason": "default raw-DN assumption",
        "boa_offset_applied": False,
    }


def _sensing_time(meta: dict, paths: Sequence[str], source: str = "") -> str | None:
    """Determine scene sensing time (UTC) from metadata, filenames or scene folder."""
    for key in ("time", "sensing_time", "acquisition_time", "date", "sensing_date"):
        val = meta.get(key)
        if val:
            text = str(val).strip()
            if "T" in text or " " in text:
                return text
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
                return text + "T00:00:00Z"
    stems = [os.path.splitext(os.path.basename(str(p)))[0] for p in (paths or [])]
    if source:
        stems.append(os.path.basename(str(source)))
        stems.append(str(source))
    for stem in stems:
        m = re.search(r"(20\d{2})(\d{2})(\d{2})[T_]?(\d{2})(\d{2})(\d{2})?", stem)
        if m:
            y, mo, d, hh, mm = (int(m.group(i)) for i in range(1, 6))
            ss = int(m.group(6) or 0)
            try:
                return dt.datetime(
                    y, mo, d, hh, mm, ss, tzinfo=dt.timezone.utc
                ).isoformat()
            except ValueError:
                continue
        m = re.search(r"(20\d{2})[_-](\d{2})[_-](\d{2})", stem)
        if m:
            return "{}-{}-{}T00:00:00Z".format(*m.groups())
    return None


def estimate_plan_geometry(
    headers: Sequence[dict], meta: dict, paths: Sequence[str], source: str = ""
) -> dict:
    """Estimate solar geometry from raster centre + sensing time when metadata lacks it.

    Returns a plain dict with ``sza_deg``, ``solar_azimuth_deg``,
    ``earth_sun_distance``, ``source`` and ``latitude``/``longitude`` when
    estimation succeeds; otherwise an empty dict.
    """
    out: dict[str, object] = {}
    lat = rc._num(meta.get("center_lat") or meta.get("latitude"))
    lon = rc._num(meta.get("center_lon") or meta.get("longitude"))
    if (lat is None or lon is None) and headers:
        for h in headers:
            bounds = h.get("bounds")
            crs_text = h.get("crs")
            if not bounds or len(bounds) != 4 or not crs_text:
                continue
            try:
                from pyproj import CRS as ProjCRS, Transformer

                cx = (float(bounds[0]) + float(bounds[2])) / 2.0
                cy = (float(bounds[1]) + float(bounds[3])) / 2.0
                src_crs = ProjCRS.from_user_input(crs_text)
                if src_crs.is_geographic:
                    lon, lat = cx, cy
                else:
                    transformer = Transformer.from_crs(
                        src_crs, "EPSG:4326", always_xy=True
                    )
                    lon, lat = transformer.transform(cx, cy)
                break
            except Exception:
                continue
    if lat is None or lon is None:
        return out
    when = _sensing_time(meta, paths, source)
    if not when:
        return out
    try:
        est = rc.estimate_sun_geometry(lat, lon, when)
    except (ValueError, TypeError):
        return out
    out.update(est)
    out["latitude"] = round(float(lat), 5)
    out["longitude"] = round(float(lon), 5)
    out["sensing_time"] = when
    return out


def build_auto_plan(
    source: str,
    sensor_override: str = "",
    steps_override: str = "",
    options: dict | None = None,
    *,
    controlled_scope: bool = True,
) -> dict:
    """Produce a complete, deterministic zero-touch execution plan for one scene.

    The plan contains only plain JSON-serializable values, is independent of
    grass.script, and is used by ``i.rsprep.suite`` and unit tests.

    ``controlled_scope=True`` enforces the 12-family research data-source scope
    defined in :data:`rsprep_sources.SOURCE_SCOPE` during automatic sensor
    identification.
    """
    opts = options or {}
    disc = discover_scene(source)
    headers = (
        [raster_header(p) for p in disc["paths"]]
        if disc["kind"] != "grass_maps"
        else []
    )
    meta = _read_simple_metadata(disc["metadata"]) if disc["metadata"] else {}
    sensor, confidence, evidence = detect_sensor(
        disc["paths"], disc["metadata"], meta, controlled=controlled_scope
    )
    scope_notice = ""
    if "outside_controlled_source_scope" in evidence:
        scope_notice = (
            "detected source is outside the controlled 12-family scope; "
            "degraded to generic channel (still processable, no mismatched "
            "sensor radiative-transfer preset applied)"
        )
    if sensor_override and sensor_override.strip() not in ("", "auto"):
        override = sensor_override.strip()
        resolved = rsrc.alias_to_preset(override, controlled=controlled_scope)
        sensor = resolved or (
            override
            if os.path.isfile(
                os.path.join(
                    os.path.dirname(os.path.abspath(__file__)),
                    "..",
                    "config",
                    override + ".json",
                )
            )
            else "generic"
        )
        confidence = 1.0
        evidence = "user override"
        scope_notice = ""
        if controlled_scope and not rsrc.is_in_controlled_scope(sensor):
            scope_notice = (
                "explicit sensor='{}' is outside the controlled 12-family scope; "
                "honoured for expert override".format(sensor)
            )
    base_cfg = (
        load_sensor_config(sensor)
        if sensor != "generic"
        else {
            "name": "generic",
            "bands": [],
            "pixel_size_m": 30.0,
            "sensor_altitude_m": 705000.0,
            "quantification": None,
            "saturation_dn": 65535.0,
            "wv_capable": False,
        }
    )
    modality, modality_evidence = rsrc.detect_modality(
        disc["paths"], headers, base_cfg, meta
    )
    if disc["kind"] != "grass_maps":
        mapping = map_bands_to_sensor(disc["paths"], base_cfg)
        band_names = mapping["band_names"]
        wavelengths = mapping["wavelengths"]
        # For unknown sensors, promote the spectral roles inferred by
        # map_bands_to_sensor so APDA / cirrus capabilities are preserved.
        if sensor == "generic":
            for key in (
                "wv_capable",
                "wv_absorption_um",
                "wv_windows_um",
                "cirrus_um",
                "quantification",
                "sensor_altitude_m",
                "pixel_size_m",
                "saturation_dn",
            ):
                if mapping["cfg"].get(key) is not None:
                    base_cfg[key] = mapping["cfg"][key]
        disc["paths"] = list(mapping["paths"])  # canonical sensor band order
        pan_path = disc["pan"] or mapping["pan"]
        cfg = build_scene_sensor_config(
            base_cfg,
            band_names,
            wavelengths,
            pan_path=pan_path,
            source_sensor=sensor,
            assumed_wavelengths=mapping["assumed_wavelengths"],
        )
        level = detect_product_level(meta, disc["paths"], headers)
        pixel_size = None
        for h in headers:
            if h.get("res") and h["res"][0] > 0:
                pixel_size = float(h["res"][0])
                break
    else:
        names = [b["name"] for b in base_cfg["bands"] if not b.get("is_pan", False)]
        band_names = names[: len(disc["maps"])] or [
            "B{}".format(i + 1) for i in range(len(disc["maps"]))
        ]
        wavelengths = [
            float(b["wavelength_um"])
            for b in base_cfg["bands"]
            if not b.get("is_pan", False)
        ][: len(band_names)]
        cfg = build_scene_sensor_config(
            base_cfg, band_names, wavelengths, source_sensor=sensor
        )
        mapping = {"warnings": [], "unmatched": [], "assumed_wavelengths": False}
        pan_path = None
        level = detect_product_level(meta, disc["maps"], [])
        pixel_size = None
        profile = {
            "band_names": [],
            "wavelengths_um": [],
            "calibration": {},
            "quantification": None,
            "modality": modality,
            "esun": [],
            "evidence": [modality_evidence],
        }

    if disc["kind"] != "grass_maps":
        profile = rsrc.resolve_scene_profile(
            source, disc["paths"], headers, meta, cfg, sensor, modality
        )
        # Explicit GDAL / ENVI / vendor wavelengths override nominal preset values
        if (
            profile["wavelengths_um"]
            and len(profile["wavelengths_um"]) == len(cfg["bands"])
            and any(
                e in profile["evidence"]
                for e in ("gdal:wavelength_override", "envi_hdr:wavelengths")
            )
        ):
            wavelengths = [float(w) for w in profile["wavelengths_um"]]
            for b, w in zip(cfg["bands"], wavelengths):
                b["wavelength_um"] = w
            if profile["band_names"] and len(profile["band_names"]) == len(band_names):
                band_names = list(profile["band_names"])
                for b, n in zip(cfg["bands"], band_names):
                    b["name"] = n
                cfg["optical_bands"] = list(band_names)
        if profile["quantification"] and not cfg.get("quantification"):
            cfg["quantification"] = float(profile["quantification"])
        if profile["evidence"]:
            evidence = evidence + "|" + ",".join(profile["evidence"])
        # Re-detect modality from the resolved wavelengths (e.g. thermal tags)
        if profile["wavelengths_um"] and modality == "optical":
            wl = profile["wavelengths_um"]
            if sum(1 for w in wl if w > 3.0) > len(wl) / 2:
                modality, modality_evidence = "thermal", "resolved_wavelengths"

    steps = [
        s.strip()
        for s in (
            steps_override
            or opts.get("steps")
            or "meta,calibrate,cloud,geo,atmospheric,topo,pansharp,qa"
        ).split(",")
        if s.strip()
    ]
    solar_geom = estimate_plan_geometry(headers, meta, disc["paths"], source=source)
    fallbacks: dict[str, str] = {}
    if scope_notice:
        fallbacks["source_scope"] = scope_notice
    if not disc["metadata"]:
        if solar_geom:
            fallbacks["metadata"] = (
                "no MTL/XML/JSON found; solar geometry estimated from centre "
                "({:.3f}, {:.3f}) at {}".format(
                    solar_geom["latitude"],
                    solar_geom["longitude"],
                    solar_geom["sensing_time"],
                )
            )
        else:
            fallbacks["metadata"] = (
                "no MTL/XML/JSON found; using sensor geometry defaults"
            )
    if not level["needs_calibration"] and "calibrate" in steps:
        steps.remove("calibrate")
        fallbacks["calibrate"] = level["reason"]
    if not level["needs_atmospheric"] and "atmospheric" in steps:
        steps.remove("atmospheric")
        fallbacks["atmospheric"] = level["reason"]
    if not cfg.get("wv_capable") and level["needs_atmospheric"]:
        fallbacks["wv"] = (
            "no 940 nm water-vapor bands in this sensor/subset; default 2.0 g/cm2"
        )
    if not disc["dem"]:
        fallbacks["topo"] = "no DEM discovered; topographic correction skipped"
    if not pan_path and not opts.get("pan"):
        fallbacks["pansharp"] = "no panchromatic band discovered; pansharpening skipped"
    if not (
        disc["rpc"]
        or disc["reference"]
        or cfg.get("bowtie")
        or opts.get("rpc")
        or opts.get("reference")
    ):
        fallbacks["geo"] = (
            "no RPC/reference/bowtie geometry available; geometric step skipped"
        )
    if not disc["qa_band"]:
        fallbacks["qa_band"] = (
            "no SCL/BQA file discovered; spectral cloud/shadow/snow tests used"
        )

    # Non-optical modalities: keep geometry / terrain / QA / export, but skip
    # radiative-transfer steps that assume VNIR/SWIR solar reflectance.
    if modality in ("sar", "thermal"):
        fallbacks["modality"] = "{} ({})".format(modality, modality_evidence)
        for step, reason in (
            (
                "atmospheric",
                "{} data: VNIR/SWIR atmospheric reflectance model not applicable".format(
                    modality.upper()
                ),
            ),
            (
                "cloud",
                "{} data: optical spectral cloud/shadow classifier not applicable".format(
                    modality.upper()
                ),
            ),
            (
                "calibrate",
                "{} data: optical reflectance calibration not applicable".format(
                    modality.upper()
                ),
            ),
        ):
            if step in steps:
                steps.remove(step)
                fallbacks[step] = reason
        if modality == "sar" and "pansharp" in steps:
            steps.remove("pansharp")
            fallbacks["pansharp"] = "SAR data: optical pan-sharpening not applicable"
    # Hyperspectral scenes may carry 100+ bands; LUT is built for all wavelengths.
    if modality == "hyperspectral":
        fallbacks["modality"] = "hyperspectral ({} bands, per-wavelength LUT)".format(
            len(wavelengths)
        )

    return {
        "source": source,
        "discovery": disc,
        "sensor": sensor,
        "sensor_confidence": confidence,
        "sensor_evidence": evidence,
        "source_scope": {
            "controlled": bool(controlled_scope),
            "source_group": rsrc.source_group_of(sensor),
            "allowed_presets": rsrc.list_controlled_presets()
            if controlled_scope
            else rsrc.list_presets(),
            "notice": scope_notice or None,
        },
        "sensor_config": cfg,
        "modality": modality,
        "modality_evidence": modality_evidence,
        "source_profile": profile,
        "band_names": band_names,
        "wavelengths": wavelengths,
        "headers": headers,
        "geometry_estimate": solar_geom,
        "product_level": level,
        "pixel_size_m": pixel_size or cfg.get("pixel_size_m", 30.0),
        "steps": steps,
        "warnings": mapping.get("warnings", []) + list(mapping.get("unmatched", [])),
        "fallbacks": fallbacks,
    }


# Backwards-compatible alias
detect_modality = rsrc.detect_modality


def stats_of_raster_via_grass(map_name: str) -> dict:
    """Query coarse statistics of a GRASS raster using r.univar (optional helper)."""
    import grass.script as gs

    try:
        out = gs.parse_command("r.univar", map=map_name, flags="g", quiet=True)
        return {k: float(v) for k, v in out.items() if v not in ("", None)}
    except Exception:
        return {}
