############################################################################
#
# LIBRARY:       rsprep_crs.py (shared library)
# AUTHOR(S):    LanQi
# ORGANIZATION: School of Gannan Normal University
# ADVISOR:      Associate Professor Wang Dehui from Gannan Normal University
# PURPOSE:      Automatic CRS detection, temporary GRASS location bootstrap and reprojection.
# VERSION:      1.0.0
# COPYRIGHT:    (C) 2026 LanQi (School of Gannan Normal University）
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
# LICENSE:      GPL-2.0-or-later (see LICENSE)
#
############################################################################
"""Automatic CRS detection, temporary GRASS location bootstrap and reprojection.

GRASS binds CRS to a *Location*, so a module running inside a session cannot
switch projections in-process. This helper solves the mismatch transparently:

1. Inspect the user's input rasters / metadata for a CRS.
2. Compare with the active GRASS session Location CRS.
3. When they differ, create an ASCII-safe temporary GRASS Location matching the
   input CRS, and re-enter the calling addon inside a child GRASS session.
4. After the child finishes, reproject the exported deliverable GeoTIFFs to the
   requested target CRS (``session`` by default, ``source`` or ``EPSG:xxxx``),
   then remove the temporary Location unless ``keep_temp`` was requested.

The module is pure Python + rasterio (no grass.script import at module level)
so that detection, equality and reprojection can be unit-tested standalone.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

try:
    import rasterio
    from rasterio.crs import CRS as RioCRS
    from rasterio.warp import Resampling, calculate_default_transform, reproject
except ImportError:  # pragma: no cover
    rasterio = None
    RioCRS = None

__all__ = [
    "TEMP_RUN_ENV",
    "cleanup_temp_location",
    "create_temp_location",
    "crs_equal",
    "current_session_crs",
    "detect_input_crs",
    "find_grass_executable",
    "parse_crs_ref",
    "reproject_deliverables",
    "reproject_geotiff",
    "run_in_temp_location",
    "temp_location_needed",
]

TEMP_RUN_ENV = "RSPREP_TEMP_LOCATION_RUN"
_RESAMPLING = {
    "nearest": Resampling.nearest if rasterio else None,
    "bilinear": Resampling.bilinear if rasterio else None,
    "cubic": Resampling.cubic if rasterio else None,
    "average": Resampling.average if rasterio else None,
}


def _as_crs(value):
    """Convert an EPSG code / string / WKT / rasterio CRS into a rasterio CRS."""
    if value is None or RioCRS is None:
        return None
    if isinstance(value, RioCRS):
        return value
    if isinstance(value, int):
        try:
            return RioCRS.from_epsg(value)
        except Exception:
            return None
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return RioCRS.from_user_input(text)
    except Exception:
        return None


def parse_crs_ref(ref, session_crs: dict | None = None, src_crs: dict | None = None):
    """Resolve ``session``, ``source`` or ``EPSG:xxxx`` to a rasterio CRS."""
    token = str(ref or "session").strip()
    low = token.lower()
    if low in ("", "session", "auto", "native_session"):
        return _as_crs((session_crs or {}).get("crs"))
    if low in ("source", "data", "input", "native"):
        return _as_crs((src_crs or {}).get("crs"))
    return _as_crs(token)


def _grass_gisenv() -> dict:
    """Return active GRASS session environment via grass.script when available."""
    try:
        import grass.script as gs

        return dict(gs.gisenv())
    except Exception:
        return {}


def find_grass_executable() -> str | None:
    """Locate the GRASS launcher for the current installation."""
    env = os.environ.get("RSPREP_GRASS_EXE")
    if env and os.path.isfile(env):
        return env
    gisbase = os.environ.get("GISBASE", "") or _grass_gisenv().get("GISBASE", "")
    if gisbase:
        parent = os.path.dirname(os.path.normpath(gisbase))
        for name in (
            "grass86.bat",
            "grass84.bat",
            "grass83.bat",
            "grass.bat",
            "grass86",
            "grass84",
            "grass83",
            "grass",
        ):
            cand = os.path.join(parent, "bin", name)
            if os.path.isfile(cand):
                return cand
        # Unix-style GISBASE itself contains bin/grass
        cand = os.path.join(gisbase, "bin", "grass")
        if os.path.isfile(cand):
            return cand
    for name in ("grass", "grass86", "grass84", "grass83"):
        found = shutil.which(name)
        if found:
            return found
    # Standard OSGeo4W installations: honour OSGEO4W_ROOT first, then probe
    # conventional roots on every mounted drive instead of a hard-coded path.
    roots = []
    for key in ("OSGEO4W_ROOT", "OSGEO4W_HOME", "OSGEO4W_ROOT_MSYS"):
        val = os.environ.get(key, "")
        if val:
            roots.append(val.replace("\\", "/"))
    roots.append("C:/OSGeo4W")
    if os.name == "nt":
        import string

        for drive in string.ascii_uppercase:
            roots.append("{}:/OSGeo4W".format(drive))
    roots += ["/opt/osgeo4w", "/usr/local/osgeo4w"]
    for root in roots:
        bin_dir = os.path.join(root, "bin")
        if not os.path.isdir(bin_dir):
            continue
        for name in (
            "grass86.bat",
            "grass84.bat",
            "grass83.bat",
            "grass.bat",
            "grass86",
            "grass84",
            "grass83",
            "grass",
        ):
            cand = os.path.join(bin_dir, name)
            if os.path.isfile(cand):
                return cand
    for cand in ("/usr/bin/grass", "/usr/local/bin/grass"):
        if os.path.isfile(cand):
            return cand
    return None


def _epsg_from_proj_info(text: str) -> int | None:
    """Derive an EPSG code from a GRASS PROJ_INFO block."""
    if not text:
        return None
    m = re.search(r"\bepsg\s*[:=]\s*(\d{4,5})", text, re.IGNORECASE)
    if m:
        return int(m.group(1))
    m = re.search(
        r"name\s*:\s*WGS\s*84\s*/\s*UTM\s*zone\s*(\d{1,2})([NS])", text, re.IGNORECASE
    )
    if m:
        return (32600 if m.group(2).upper() == "N" else 32700) + int(m.group(1))
    proj = re.search(r"^proj\s*:\s*(\S+)", text, re.IGNORECASE | re.MULTILINE)
    zone = re.search(r"^zone\s*:\s*(\d{1,2})", text, re.IGNORECASE | re.MULTILINE)
    if proj and zone and proj.group(1).lower() == "utm":
        south = re.search(r"^south\s*:\s*([yn])", text, re.IGNORECASE | re.MULTILINE)
        hemi = "S" if south and south.group(1).lower() == "y" else "N"
        return (32600 if hemi == "N" else 32700) + int(zone.group(1))
    return None


def current_session_crs() -> dict:
    """Return CRS information of the active GRASS session (or empty dict)."""
    genv = _grass_gisenv()
    gisdbase = os.environ.get("GISDBASE", "") or genv.get("GISDBASE", "")
    location = os.environ.get("LOCATION_NAME", "") or genv.get("LOCATION_NAME", "")
    mapset = os.environ.get("MAPSET", "") or genv.get("MAPSET", "")
    epsg = os.environ.get("PROJ_EPSG", "") or genv.get("PROJ_EPSG", "")
    proj_text = ""
    proj_file = ""
    if gisdbase and location:
        for cand in (
            os.path.join(gisdbase, location, "PERMANENT", "PROJ_INFO"),
            os.path.join(gisdbase, location, mapset or "PERMANENT", "PROJ_INFO"),
        ):
            if os.path.isfile(cand):
                proj_file = cand
                try:
                    with open(proj_file, "r", encoding="utf-8", errors="replace") as fh:
                        proj_text = fh.read()
                except OSError:
                    proj_text = ""
                break
    else:
        proj_file = ""
    if not epsg:
        try:
            import grass.script as gs

            j = str(gs.read_command("g.proj", flags="j", quiet=True) or "").strip()
            m = re.search(r"EPSG:(\d{4,5})", j, re.IGNORECASE)
            if m:
                epsg = m.group(1)
            elif j:
                # Many official locations (e.g. nc_spm_08_grass7) store a
                # full PROJ string without an EPSG tag. Let PROJ identify it.
                derived = _as_crs(j)
                if derived is not None and derived.to_epsg():
                    epsg = str(derived.to_epsg())
        except Exception:
            pass
    if not epsg and proj_text:
        derived = _epsg_from_proj_info(proj_text)
        if derived:
            epsg = str(derived)
    crs = _as_crs("EPSG:" + epsg) if epsg.isdigit() else None
    if crs is None and proj_text:
        crs = _as_crs(proj_text)
    if crs is not None and not epsg.isdigit() and crs.to_epsg():
        epsg = str(crs.to_epsg())
    return {
        "gisdbase": gisdbase,
        "location": location,
        "mapset": mapset,
        "epsg": int(epsg) if epsg.isdigit() else None,
        "crs": crs,
        "proj_info": proj_file,
        "proj_text": proj_text,
    }


def _epsg_from_metadata(text: str) -> int | None:
    """Extract an EPSG code or UTM zone from Landsat MTL / Sentinel-2 XML."""
    if not text:
        return None
    m = re.search(r"EPSG[\":'\s]+(\d{4,5})", text, re.IGNORECASE)
    if m:
        return int(m.group(1))
    m = re.search(r"UTM\s*ZONE\s*[:=\s>]*([0-9]{1,2})\s*([NS])?", text, re.IGNORECASE)
    if m:
        zone = int(m.group(1))
        hemi = (m.group(2) or "N").upper()
        if 1 <= zone <= 60:
            return (32600 if hemi == "N" else 32700) + zone
    m = re.search(
        r"HORIZONTAL_CS_NAME[^>]*>\s*WGS\s*84\s*/\s*UTM\s*zone\s*(\d{1,2})([NS])",
        text,
        re.IGNORECASE,
    )
    if m:
        zone = int(m.group(1))
        return (32600 if m.group(2).upper() == "N" else 32700) + zone
    return None


def detect_input_crs(paths: Sequence[str], metadata: str | None = None) -> dict:
    """Detect the CRS of user input from GeoTIFF headers and/or scene metadata."""
    result: dict[str, object] = {
        "crs": None,
        "epsg": None,
        "wkt": None,
        "source": None,
        "bounds": None,
        "res": None,
        "width": None,
        "height": None,
    }
    if rasterio is not None:
        for p in paths or []:
            if not p or not os.path.isfile(str(p)):
                continue
            try:
                with rasterio.open(str(p)) as src:
                    crs = src.crs
                    if crs is not None:
                        result["crs"] = crs
                        result["epsg"] = crs.to_epsg()
                        result["wkt"] = crs.to_wkt()
                        result["source"] = "raster:" + os.path.basename(str(p))
                        result["bounds"] = tuple(src.bounds)
                        result["res"] = tuple(src.res)
                        result["width"] = src.width
                        result["height"] = src.height
                        break
            except Exception:
                continue
    if result["crs"] is None and metadata and os.path.isfile(metadata):
        try:
            with open(metadata, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            epsg = _epsg_from_metadata(text)
            if epsg:
                result["epsg"] = epsg
                result["crs"] = _as_crs(epsg)
                result["source"] = "metadata:" + os.path.basename(metadata)
        except OSError:
            pass
    return result


def crs_equal(a, b) -> bool:
    """Return True when two CRS references are equivalent (unknown => True)."""
    ca = a.get("crs") if isinstance(a, dict) else _as_crs(a)
    cb = b.get("crs") if isinstance(b, dict) else _as_crs(b)
    if ca is None or cb is None:
        return True  # conservative: never spawn a temp location on unknown CRS
    if ca == cb:
        return True
    ea, eb = ca.to_epsg(), cb.to_epsg()
    if ea is not None and eb is not None:
        return ea == eb
    try:
        wa = ca.to_wkt().replace(" ", "")
        wb = cb.to_wkt().replace(" ", "")
        return wa == wb
    except Exception:
        return False


def temp_location_needed(
    src_crs: dict, session_crs: dict, target_crs: str = "session"
) -> bool:
    """Whether the chain must be executed in a temporary GRASS Location."""
    if not (src_crs or {}).get("crs"):
        return False
    if not (session_crs or {}).get("crs"):
        return False
    return not crs_equal(src_crs, session_crs)


def _ascii_temp_base(session_crs: dict) -> str:
    """Pick an ASCII-only GISDBASE so GDAL/Windows paths stay portable."""
    candidates = [
        os.environ.get("RSPREP_TEMP_GISDBASE", ""),
        os.environ.get("TMPDIR", ""),
        os.environ.get("TEMP", ""),
        os.environ.get("TMP", ""),
        tempfile.gettempdir(),
    ]
    for cand in candidates:
        if cand and os.path.isdir(cand) and cand.isascii():
            return cand
    return tempfile.gettempdir()


def create_temp_location(
    crs_ref, base_dir: str | None = None, tag: str = "scene"
) -> str:
    """Create a new GRASS Location matching ``crs_ref`` and return its path."""
    grass_exe = find_grass_executable()
    if not grass_exe:
        raise RuntimeError(
            "GRASS executable not found; cannot create temporary location"
        )
    crs = _as_crs(crs_ref.get("crs") if isinstance(crs_ref, dict) else crs_ref)
    if crs is None:
        raise RuntimeError("Input CRS is unknown; cannot create temporary location")
    base = base_dir or _ascii_temp_base(current_session_crs())
    os.makedirs(base, exist_ok=True)
    safe_tag = re.sub(r"[^A-Za-z0-9_]", "_", tag)[:32] or "scene"
    loc = os.path.join(base, "rsprep_tmp_{}_{}".format(safe_tag, os.getpid()))
    if os.path.isdir(loc):
        shutil.rmtree(loc, ignore_errors=True)

    epsg = crs.to_epsg()
    wkt_file = None
    if epsg:
        crs_arg = "EPSG:{}".format(epsg)
    else:
        fd, wkt_file = tempfile.mkstemp(prefix="rsprep_crs_", suffix=".wkt", dir=base)
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(crs.to_wkt())
        crs_arg = wkt_file
    # GRASS -c/-e takes the *Location* path and creates PERMANENT inside it.
    cmd = [grass_exe, "-c", crs_arg, "-e", loc]
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=(os.name == "nt"),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if os.name == "nt"
            else 0,
        )
        default_wind = os.path.join(loc, "PERMANENT", "DEFAULT_WIND")
        if proc.returncode != 0 or not os.path.isfile(default_wind):
            msg = (proc.stderr or proc.stdout or b"").decode("utf-8", "replace")
            raise RuntimeError(
                "Failed to create temporary GRASS location: " + msg[-800:]
            )
    finally:
        if wkt_file and os.path.isfile(wkt_file):
            os.remove(wkt_file)
    return loc


def run_in_temp_location(
    module: str,
    options: dict[str, str],
    flags: Sequence[str],
    loc_path: str,
    extra_env: dict[str, str] | None = None,
) -> int:
    """Run ``module`` inside a child GRASS session bound to ``loc_path``."""
    grass_exe = find_grass_executable()
    if not grass_exe:
        raise RuntimeError("GRASS executable not found")
    mapset = os.path.join(loc_path, "PERMANENT")
    # On Windows, `grass --exec i.rsprep.suite` can silently fail to resolve
    # multi-dot addon names. Launching the installed .py script with GRASS's
    # own Python interpreter is deterministic and avoids the .bat wrapper.
    addon_base = os.environ.get("GRASS_ADDON_BASE") or os.path.join(
        os.environ.get("APPDATA", ""), "GRASS8", "addons"
    )
    script = os.path.join(addon_base, "scripts", module + ".py")
    if os.path.isfile(script):
        py = os.environ.get("GRASS_PYTHON", "")
        if not py or not os.path.isfile(py):
            bindir = os.path.dirname(grass_exe)
            py = os.path.join(bindir, "python3.exe" if os.name == "nt" else "python3")
        module_cmd = [py, script]
    else:
        module_cmd = [module]
    parts = [grass_exe, mapset, "--exec"] + module_cmd
    parts += [
        "{}={}".format(k, v) for k, v in options.items() if v is not None and v != ""
    ]
    parts += ["-" + f for f in flags]
    env = os.environ.copy()
    # A child GRASS session must own a fresh GISRC; inheriting the parent's
    # GISRC causes Windows sessions to contend on the same rc/lock file.
    env.pop("GISRC", None)
    env.pop("GIS_LOCK", None)
    env[TEMP_RUN_ENV] = "1"
    if extra_env:
        env.update(extra_env)
    if os.name == "nt":
        cmd = " ".join('"' + str(p).replace('"', '\\"') + '"' for p in parts)
    else:
        cmd = parts
    try:
        proc = subprocess.run(
            cmd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=(os.name == "nt"),
            timeout=900,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if os.name == "nt"
            else 0,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Temporary-location chain timed out after 900 s") from exc
    out = (proc.stdout or b"").decode("utf-8", "replace")
    err = (proc.stderr or b"").decode("utf-8", "replace")
    if out.strip():
        sys.stdout.write(out)
    if err.strip():
        sys.stderr.write(err)
    return proc.returncode


def reproject_geotiff(
    src: str, dst: str, dst_crs, resampling: str = "bilinear", nodata: float = -9999.0
) -> str:
    """Reproject one GeoTIFF to ``dst_crs`` and write Float32 GeoTIFF to ``dst``."""
    target = _as_crs(dst_crs)
    if target is None or rasterio is None:
        raise RuntimeError("Target CRS or rasterio unavailable")
    tmp = dst + ".reproj.tif"
    with rasterio.open(src) as sds:
        src_crs = sds.crs
        if src_crs is None or crs_equal(src_crs, target):
            shutil.copy2(src, dst)
            return dst
        transform, width, height = calculate_default_transform(
            src_crs, target, sds.width, sds.height, *sds.bounds
        )
        profile = sds.profile.copy()
        for key in ("blockxsize", "blockysize", "interleave", "compress", "tiled"):
            profile.pop(key, None)
        # Preserve lossless high-definition GeoTIFF layout across reprojection:
        # full float32 + DEFLATE + floating-point predictor + tiled BigTIFF-safe.
        profile.update(
            {
                "crs": target,
                "transform": transform,
                "width": width,
                "height": height,
                "dtype": "float32",
                "nodata": nodata,
                "count": 1,
                "compress": "DEFLATE",
                "predictor": 3,
                "zlevel": 6,
                "bigtiff": "IF_SAFER",
                "tiled": True,
                "blockxsize": 256,
                "blockysize": 256,
            }
        )
        src_tags = dict(sds.tags())
        src_descriptions = list(sds.descriptions)
        with rasterio.open(tmp, "w", **profile) as dds:
            if src_tags:
                dds.update_tags(**src_tags)
            # Refresh CRS / resolution tags so they describe the delivered grid
            epsg = target.to_epsg()
            dds.update_tags(
                CRS="EPSG:{}".format(epsg) if epsg else str(target),
                PIXEL_SIZE_M="{:.3f}".format(abs(float(transform.a))),
                REPROJECTED_FROM=str(src_tags.get("CRS", "unknown")),
            )
            for band in range(1, sds.count + 1):
                if band - 1 < len(src_descriptions) and src_descriptions[band - 1]:
                    dds.set_band_description(band, src_descriptions[band - 1])
                arr = sds.read(band).astype(np.float32)
                arr[~np.isfinite(arr)] = nodata
                reproject(
                    source=arr,
                    destination=rasterio.band(dds, band),
                    src_transform=sds.transform,
                    src_crs=src_crs,
                    src_nodata=sds.nodata if sds.nodata is not None else nodata,
                    dst_transform=transform,
                    dst_crs=target,
                    dst_nodata=nodata,
                    resampling=_RESAMPLING.get(resampling, Resampling.bilinear),
                )
    shutil.move(tmp, dst)
    return dst


def reproject_deliverables(
    export_dir: str, dst_crs, resampling: str = "bilinear", nodata: float = -9999.0
) -> list[str]:
    """Reproject all exported GeoTIFFs in ``export_dir`` in place."""
    target = _as_crs(dst_crs)
    if target is None or not os.path.isdir(export_dir):
        return []
    done = []
    for name in sorted(os.listdir(export_dir)):
        if not name.lower().endswith((".tif", ".tiff")):
            continue
        path = os.path.join(export_dir, name)
        try:
            reproject_geotiff(path, path, target, resampling=resampling, nodata=nodata)
            done.append(path)
        except Exception:
            continue
    return done


def cleanup_temp_location(loc_path: str | None) -> None:
    """Remove a temporary GRASS Location created by ``create_temp_location``."""
    if not loc_path or not os.path.isdir(loc_path):
        return
    base = os.path.basename(loc_path)
    if base.startswith("rsprep_tmp_"):
        shutil.rmtree(loc_path, ignore_errors=True)
