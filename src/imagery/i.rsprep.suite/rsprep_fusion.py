############################################################################
#
# LIBRARY:       rsprep_fusion.py (shared library)
# AUTHOR(S):    LanQi
# ORGANIZATION: School of Gannan Normal University
# ADVISOR:      Associate Professor Wang Dehui from Gannan Normal University
# PURPOSE:      In-process fused execution engine for the i.rsprep.suite chain.
# VERSION:      1.0.0
# COPYRIGHT:    (C) 2026 LanQi (School of Gannan Normal University）
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
# LICENSE:      GPL-2.0-or-later (see LICENSE)
#
############################################################################
"""In-process fused execution engine for the i.rsprep.suite chain.

Unlike the modular pipeline (which launches one GRASS addon per step and
round-trips every intermediate cube through GeoTIFF / GRASS raster), the fused
engine reads the user's bands once, runs all algorithmic steps in memory using
the shared ``physac_core`` / ``rsprep_core`` functions, and writes the final
products once. It therefore preserves numerical parity with the atomic modules
while avoiding repeated disk I/O and process startup.

This module has no ``grass.script`` import at module level, so the entire
preprocessing chain can be unit-tested against real GeoTIFFs without GRASS.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple


def _ensure_gdal_data():
    """Ensure GDAL can locate ``gdalvrt.xsd`` before GDAL/rasterio is loaded.

    Some OSGeo4W GRASS sessions (including GUI windows opened before the
    runtime data files were installed) start without ``GDAL_DATA`` defined.
    ``import rasterio`` then emits ``Warning 3: Cannot find gdalvrt.xsd``.
    Locate the schema from the GRASS/OSGeo4W root and set ``GDAL_DATA`` only
    if the current setting lacks it.
    """
    cur = os.environ.get("GDAL_DATA")
    if cur and os.path.isfile(os.path.join(cur, "gdalvrt.xsd")):
        return cur
    import sys

    roots = []
    for var in ("OSGEO4W_ROOT", "GISBASE"):
        val = os.environ.get(var)
        if val:
            p = os.path.abspath(val)
            roots.extend([p] + [os.path.dirname(p) for _ in range(3)])
    exe = os.path.abspath(sys.executable)
    roots.extend(
        [os.path.dirname(exe)]
        + [os.path.dirname(os.path.dirname(exe)) for _ in range(2)]
    )
    for r in roots:
        cand = os.path.join(r, "share", "gdal")
        if os.path.isfile(os.path.join(cand, "gdalvrt.xsd")):
            os.environ["GDAL_DATA"] = cand
            return cand
    return cur


_ensure_gdal_data()

import numpy as np

try:
    import rasterio
    from rasterio.enums import Resampling
except ImportError:  # pragma: no cover
    rasterio = None
    Resampling = None

import physac_core as pc
import rsprep_auto as ra
import rsprep_core as rc
import rsprep_sources as rsrc

__all__ = [
    "QUALITY_PROFILES",
    "fused_scene",
    "import_grass_bands",
    "write_geotiffs",
    "write_qa_html",
]

NODATA = pc.NODATA


def _vrt_of_tifs(tifs: Sequence[str], path: str) -> str:
    """Build a lightweight multi-band GDAL VRT referencing existing single-band
    GeoTIFFs. This avoids re-encoding the reflectance cube when importing into
    GRASS: one ``r.in.gdal`` call reads all bands directly from the deliverables.
    """
    with rasterio.open(tifs[0]) as first:
        w, h, crs, tr, dtype, nodata = (
            first.width,
            first.height,
            first.crs,
            first.transform,
            first.dtypes[0],
            first.nodata,
        )
    gdal_type = {
        "float32": "Float32",
        "float64": "Float64",
        "uint16": "UInt16",
        "int16": "Int16",
    }.get(dtype, "Float32")
    parts = ['<VRTDataset rasterXSize="{}" rasterYSize="{}">'.format(w, h)]
    if crs is not None:
        wkt = (
            crs.to_wkt().replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        )
        parts.append("  <SRS>{}</SRS>".format(wkt))
    parts.append(
        "  <GeoTransform>{}</GeoTransform>".format(
            ", ".join(str(x) for x in (tr.c, tr.a, tr.b, tr.f, tr.d, tr.e))
        )
    )
    for i, p in enumerate(tifs, 1):
        parts.append('  <VRTRasterBand dataType="{}" band="{}">'.format(gdal_type, i))
        if nodata is not None:
            parts.append("    <NoDataValue>{}</NoDataValue>".format(nodata))
        parts.append("    <SimpleSource>")
        parts.append(
            '      <SourceFilename relativeToVRT="0">{}</SourceFilename>'.format(
                str(p).replace("&", "&amp;")
            )
        )
        parts.append("      <SourceBand>1</SourceBand>")
        parts.append("    </SimpleSource>")
        parts.append("  </VRTRasterBand>")
    parts.append("</VRTDataset>")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(parts))
    return path


def _ascii_tmpdir() -> str:
    """Return an ASCII-only temporary directory (GDAL/VRT fails on CJK paths
    produced by GRASS' ``grass8-<username>-<pid>`` session temp folder).
    """
    import tempfile

    cands = [
        os.environ.get("PHYSAC_TMPDIR"),
        os.environ.get("TEMP"),
        os.environ.get("TMP"),
        tempfile.gettempdir(),
    ]
    for c in cands:
        if not c:
            continue
        p = os.path.abspath(c)
        while os.path.basename(p).startswith("grass8-"):
            p = os.path.dirname(p)
        if p.isascii() and os.path.isdir(p):
            return p
    drive = os.path.splitdrive(os.path.abspath(__file__))[0] or "C:"
    p = os.path.join(drive + os.sep, "rsprep_tmp")
    os.makedirs(p, exist_ok=True)
    return p


def import_grass_bands(
    cube: np.ndarray,
    names: Sequence[str],
    base_profile: dict,
    exported: Sequence[str] | None,
    gs,
) -> list[str]:
    """Import a finished multi-band cube into GRASS with only two GRASS process
    startups (one ``r.in.gdal`` + one batched ``g.rename``) instead of one
    startup per band. Pixel values are bit-identical to per-band imports.
    """
    _ensure_gdal_data()
    arr = np.asarray(cube, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr[..., None]
    nb = arr.shape[-1]
    import tempfile

    tmpdir = tempfile.mkdtemp(prefix="rsprep_gi_", dir=_ascii_tmpdir())
    tmp_base = "_rsprep_imp_{}".format(os.getpid())
    source = None
    disposable = False
    try:
        if exported and len(exported) == nb:
            source = _vrt_of_tifs(exported, os.path.join(tmpdir, tmp_base + ".vrt"))
            disposable = True
        else:
            source = os.path.join(tmpdir, tmp_base + ".tif")
            transform = base_profile.get("transform")
            crs = base_profile.get("crs")
            with rasterio.open(
                source,
                "w",
                driver="GTiff",
                height=arr.shape[0],
                width=arr.shape[1],
                count=nb,
                dtype="float32",
                crs=crs,
                transform=transform,
                nodata=NODATA,
                compress="DEFLATE",
                predictor=3,
                tiled=True,
            ) as dst:
                for b in range(nb):
                    dst.write(
                        np.where(np.isfinite(arr[..., b]), arr[..., b], NODATA).astype(
                            np.float32
                        ),
                        b + 1,
                    )
            disposable = True
        gs.run_command(
            "r.in.gdal",
            input=source,
            output=tmp_base,
            flags="o",
            overwrite=True,
            quiet=True,
        )
        if nb == 1:
            src_name, dst_name = tmp_base, names[0]
            if src_name != dst_name:
                gs.run_command(
                    "g.rename",
                    raster="{},{}".format(src_name, dst_name),
                    overwrite=True,
                    quiet=True,
                )
        else:
            pairs = []
            for b, out_name in enumerate(names, 1):
                pairs += ["{}.{}".format(tmp_base, b), out_name]
            gs.run_command(
                "g.rename", raster=",".join(pairs), overwrite=True, quiet=True
            )
        return list(names)
    finally:
        if disposable and source and os.path.isfile(source):
            try:
                os.remove(source)
            except OSError:
                pass
        try:
            Path(tmpdir).rmdir()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Precision / output-quality control
# ---------------------------------------------------------------------------
# ``research`` is the default: full float32 radiometric precision, lossless
# DEFLATE + floating-point predictor, tiled BigTIFF-safe layout, dense 6S-style
# LUT grid, and a machine-readable scientific quality report. All three tiers
# preserve the original grid and CRS (no downsampling).
QUALITY_PROFILES: dict[str, dict] = {
    "fast": {
        "lut_grid": (21, 13, 5),
        "apda_iterations": 10,
        "compression": None,
        "predictor": None,
        "tiled": False,
        "overviews": False,
        "clamp_reflectance": False,
    },
    "standard": {
        "lut_grid": (31, 19, 7),
        "apda_iterations": 12,
        "compression": "DEFLATE",
        "predictor": 3,
        "tiled": True,
        "overviews": False,
        "clamp_reflectance": True,
    },
    "research": {
        "lut_grid": (41, 25, 9),
        "apda_iterations": 12,
        "compression": "DEFLATE",
        "predictor": 3,
        "tiled": True,
        "overviews": True,
        "clamp_reflectance": True,
    },
}


def quality_opts(quality: str) -> dict:
    """Resolve a quality tier name into its numeric and output options."""
    key = str(quality or "research").strip().lower()
    return QUALITY_PROFILES.get(key, QUALITY_PROFILES["research"])


def _safe(name: str) -> str:
    return (
        re.sub(r"[^A-Za-z0-9_.]", "_", os.path.basename(str(name))).strip("._") or "map"
    )


def _read_raster(
    path: str, target_shape: tuple[int, int] | None = None
) -> tuple[np.ndarray, dict]:
    """Read one GeoTIFF (single or multi-band) into float32 (H, W, B) + profile."""
    if rasterio is None or not path or not os.path.isfile(path):
        raise FileNotFoundError("Raster not found: " + str(path))
    with rasterio.open(path) as src:
        arr = src.read().astype(np.float32)
        profile = {
            "crs": src.crs,
            "transform": src.transform,
            "width": src.width,
            "height": src.height,
            "nodata": src.nodata,
            "dtype": "float32",
        }
    if arr.ndim == 2:
        arr = arr[None, ...]
    arr = np.transpose(arr, (1, 2, 0)).astype(np.float32)
    if target_shape and arr.shape[:2] != target_shape:
        arr = rc.resample_to_shape(arr, target_shape)
    return arr, profile


def _write_geotiff(
    path: str,
    arr: np.ndarray,
    base_profile: dict,
    tags: dict | None = None,
    band_desc: str | None = None,
    quality: str = "research",
) -> str:
    """Write a lossless, full-float32 GeoTIFF preserving CRS and exact grid.

    Research/standard tiers use DEFLATE + floating-point predictor + tiled
    layout (BigTIFF-safe), with embedded overviews on large scenes for fast
    visual inspection without altering the native pixel values.
    """
    a = np.asarray(arr, dtype=np.float32)
    if a.ndim == 3:
        a = a[..., 0]
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    opts = quality_opts(quality)
    profile: dict[str, object] = {
        "driver": "GTiff",
        "height": int(a.shape[0]),
        "width": int(a.shape[1]),
        "count": 1,
        "dtype": "float32",
        "crs": base_profile.get("crs"),
        "transform": base_profile.get("transform"),
        "nodata": NODATA,
        "bigtiff": "IF_SAFER",
    }
    if opts["compression"]:
        profile["compress"] = opts["compression"]
        profile["zlevel"] = 6
    if opts["predictor"]:
        profile["predictor"] = int(opts["predictor"])
    if opts["tiled"]:
        profile["tiled"] = True
        profile["blockxsize"] = 256
        profile["blockysize"] = 256
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(a, 1)
        dst.set_band_description(1, band_desc or "surface_reflectance")
        if tags:
            dst.update_tags(
                **{str(k): str(v) for k, v in tags.items() if v is not None}
            )
        if opts["overviews"] and min(a.shape) >= 1024 and Resampling is not None:
            dst.build_overviews([2, 4, 8, 16], Resampling.average)
            dst.update_tags(ns="rio_overview", resampling="average")
    return path


def probe_geotiff_spec(path):
    """Read the ACTUAL storage specification of one exported GeoTIFF."""
    with rasterio.open(path) as src:
        img = src.tags(ns="IMAGE_STRUCTURE")
        pred = src.profile.get("predictor") or img.get("PREDICTOR")
        comp = src.profile.get("compress") or img.get("COMPRESSION")
        with open(path, "rb") as fh:
            head = fh.read(4)
        return {
            "dtype": str(src.profile.get("dtype", "float32")),
            "compression": str(comp).split(".")[-1].upper() if comp else "NONE",
            "predictor": int(pred) if pred is not None else None,
            "tiled": bool(src.profile.get("tiled")),
            "overviews": bool(src.overviews(1)),
            "rows": int(src.height),
            "cols": int(src.width),
            "resolution_m": round(float(src.transform.a), 4),
            "crs": (
                "EPSG:{}".format(src.crs.to_epsg())
                if (
                    src.crs is not None
                    and getattr(src.crs, "to_epsg", None)
                    and src.crs.to_epsg()
                )
                else str(src.crs)
            ),
            "actual_bigtiff": head in (b"II+\x00", b"MM\x00+"),
        }


def _probe_output_spec(exported, shape, qopts, res_m, crs_tag):
    """Report the ACTUAL GeoTIFF layout instead of merely requested options.

    GDAL collapses a single-tile image (e.g. 256x256 with 256x256 blocks) into
    a stripped layout and only builds overviews for large scenes (>= 1024 px).
    Declaring requested flags as measured facts would mislead scientific users.
    """
    spec = {
        "dtype": "float32",
        "compression": qopts["compression"] or "NONE",
        "predictor": qopts["predictor"],
        "tiled": bool(qopts["tiled"]),
        "overviews": bool(qopts["overviews"]),
        "bigtiff": "IF_SAFER",
        "rows": int(shape[0]),
        "cols": int(shape[1]),
        "bands": int(shape[2]),
        "resolution_m": round(float(res_m), 4),
        "crs": crs_tag,
    }
    if exported and rasterio is not None and os.path.isfile(exported[0]):
        try:
            spec.update(probe_geotiff_spec(exported[0]))
        except Exception:
            pass
    else:
        # No exported file (dry_run / grass-only): emulate GDAL layout decisions.
        # GDAL collapses a single 256x256 tile into a stripped TIFF.
        spec["tiled"] = bool(qopts["tiled"]) and not (
            shape[0] == 256 and shape[1] == 256
        )
        spec["overviews"] = bool(qopts["overviews"]) and min(shape[:2]) >= 1024
    spec["requested_tiled"] = bool(qopts["tiled"])
    spec["requested_overviews"] = bool(qopts["overviews"])
    spec["layout_note"] = (
        "tiled/overviews reflect the actual GeoTIFF layout; GDAL uses stripped "
        "layout for single-tile images and builds overviews only for scenes >= 1024 px"
    )
    return spec


def write_geotiffs(
    cube: np.ndarray,
    prefix: str,
    band_names: Sequence[str],
    export_dir: str,
    base_profile: dict,
    tags: dict | None = None,
    wavelengths: Sequence[float] | None = None,
    quality: str = "research",
) -> list[str]:
    """Export the final reflectance cube as one GeoTIFF per band."""
    _ensure_gdal_data()
    out = []
    for i, name in enumerate(band_names):
        path = os.path.join(export_dir, _safe("{}_{}".format(prefix, name)) + ".tif")
        bt = dict(tags or {})
        if wavelengths and i < len(wavelengths) and wavelengths[i] is not None:
            bt["WAVELENGTH_UM"] = "{:.4f}".format(float(wavelengths[i]))
        desc = (
            "surface_reflectance {} ({:.3f} um)".format(name, float(wavelengths[i]))
            if (wavelengths and i < len(wavelengths))
            else ("surface_reflectance " + str(name))
        )
        out.append(
            _write_geotiff(
                path,
                cube[..., i],
                base_profile,
                tags=bt,
                band_desc=desc,
                quality=quality,
            )
        )
    return out


def write_qa_html(
    report: dict, path: str, title: str = "i.rsprep.suite QA report"
) -> str:
    """Write a compact standalone HTML QA report."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    rows = []
    for st in report.get("band_stats", []):
        rows.append(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                st.get("band"),
                st.get("min", "-"),
                st.get("median", "-"),
                st.get("max", "-"),
                st.get("valid_pct", "-"),
            )
        )
    meta_rows = []
    for key in (
        "sensor",
        "source_group",
        "product_level",
        "quality",
        "valid_pixel_pct",
        "clear_pct",
        "cloud_pct",
        "shadow_pct",
        "snow_pct",
        "aot550_median",
        "wv_median_g_cm2",
        "target_crs",
    ):
        if key in report:
            meta_rows.append(
                "<tr><th>{}</th><td>{}</td></tr>".format(
                    html.escape(key), html.escape(str(report[key]))
                )
            )
    rq = report.get("radiometric_qc") or {}
    if rq:
        for key in ("nonfinite_pct", "negative_pct", "over_one_pct", "sanitized"):
            if key in rq:
                meta_rows.append(
                    "<tr><th>qa:{}</th><td>{}</td></tr>".format(
                        html.escape(key), html.escape(str(rq[key]))
                    )
                )
    about = rc.about_info()
    footer = (
        "<footer style='margin-top:2rem;border-top:1px solid #d1d5db;"
        "padding-top:.8rem;font-size:.85rem;color:#4b5563'>"
        "<p><b>{title}</b> (version {version}, {license})</p>"
        "<p>Author: {author}, {org}<br>Advisor: {advisor}</p>"
        "<p>{ack}</p></footer>"
    ).format(
        title=html.escape(about["title"]),
        version=html.escape(about["version"]),
        license=html.escape(about["license"]),
        author=html.escape(about["author"]),
        org=html.escape(about["organization"]),
        advisor=html.escape(about["advisor"]),
        ack=html.escape(about["acknowledgement"]),
    )
    body = (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='author' content='{}'>"
        "<title>{}</title><style>body{{font-family:system-ui,sans-serif;margin:2rem;"
        "color:#1f2937}}table{{border-collapse:collapse;margin:1rem 0}}"
        "th,td{{border:1px solid #d1d5db;padding:.4rem .7rem;text-align:left}}"
        "th{{background:#f3f4f6}}</style></head><body><h1>{}</h1>"
        "<table>{}</table><h2>Per-band statistics</h2>"
        "<table><tr><th>Band</th><th>P1</th><th>Median</th><th>P99</th>"
        "<th>Valid %</th></tr>{}</table>{}</body></html>"
    ).format(
        html.escape(about["author"]),
        html.escape(title),
        html.escape(title),
        "".join(meta_rows),
        "".join(rows),
        footer,
    )
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body)
    return path


def _opt_num(options: dict, key: str, default: float) -> float:
    val = options.get(key, "")
    try:
        return float(val) if val not in (None, "") else default
    except (TypeError, ValueError):
        return default


def _geom_of(
    plan: dict, options: dict, explicit: set, meta: dict | None = None
) -> dict:
    est = plan.get("geometry_estimate") or {}
    geom = {
        "sza_deg": float(est.get("sza_deg", 30.0)),
        "solar_azimuth_deg": float(est.get("solar_azimuth_deg", 180.0)),
        "vza_deg": 0.0,
        "rel_az_deg": 0.0,
        "ozone_du": 300.0,
        "aerosol": "continental",
        "elevation_m": 0.0,
        "earth_sun_distance": float(est.get("earth_sun_distance", 1.0)),
        "sensor_altitude_m": float(
            plan["sensor_config"].get("sensor_altitude_m", 705000.0)
        ),
        "pixel_size_m": float(plan.get("pixel_size_m") or 30.0),
    }
    if meta:
        geom.update(
            {
                k: float(v)
                for k, v in meta.items()
                if k in geom and v is not None and rc._num(v) is not None
            }
        )
    for opt, key in (
        ("sza", "sza_deg"),
        ("solar_az", "solar_azimuth_deg"),
        ("vza", "vza_deg"),
        ("rel_az", "rel_az_deg"),
        ("ozone", "ozone_du"),
        ("pixel_size", "pixel_size_m"),
        ("sensor_altitude", "sensor_altitude_m"),
    ):
        if opt in explicit and options.get(opt) not in (None, ""):
            geom[key] = float(options[opt])
    if "aerosol" in explicit and options.get("aerosol"):
        geom["aerosol"] = str(options["aerosol"])
    elev = str(options.get("elevation", "")).strip()
    if elev and re.fullmatch(r"[-+]?\d+(\.\d+)?", elev):
        geom["elevation_m"] = float(elev)
    return geom


def fused_scene(
    scene_source: str,
    options: dict,
    flags: dict,
    explicit: set,
    prefix: str,
    scene_idx: int = 0,
    total_scenes: int = 1,
    gs=None,
    export_dir: str | None = None,
    *,
    write_grass: bool = True,
    report_dir: str | None = None,
) -> dict:
    """Execute the complete preprocessing chain for one scene in-process.

    Returns a dict with ``cube``, ``band_names``, ``wavelengths``, ``profile``,
    ``qa_map``, ``aot``, ``wv``, ``prov``, ``qa_json`` and ``qa_html``.
    """
    step_opt = (
        options.get("steps", "")
        or "meta,calibrate,cloud,geo,atmospheric,topo,mosaic,pansharp,qa"
    )
    quality = str(options.get("quality", "research") or "research").strip().lower()
    qopts = quality_opts(quality)
    plan = ra.build_auto_plan(
        scene_source,
        sensor_override=""
        if str(options.get("sensor", "auto")).lower() == "auto"
        else str(options["sensor"]),
        steps_override=step_opt,
        options=dict(options),
    )
    disc = plan["discovery"]
    cfg = plan["sensor_config"]
    band_names = list(plan["band_names"])
    wavelengths = list(plan["wavelengths"])
    steps = list(plan["steps"])
    if "geo" not in steps:
        steps.append("geo")  # fused geo is cheap and auto-skips when no evidence
    steps = [s for s in steps if s != "mosaic"]

    prov: dict[str, object] = {
        "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
        "engine": "fused",
        "scene_index": scene_idx + 1,
        "scene_count": total_scenes,
        "source": scene_source,
        "sensor": plan["sensor"],
        "sensor_confidence": plan["sensor_confidence"],
        "sensor_evidence": plan["sensor_evidence"],
        "modality": plan.get("modality", "optical"),
        "modality_evidence": plan.get("modality_evidence", ""),
        "source_scope": plan.get("source_scope") or {},
        "quality": quality,
        "source_profile_evidence": (plan.get("source_profile") or {}).get(
            "evidence", []
        ),
        "product_level": plan["product_level"],
        "band_names": band_names,
        "wavelengths_um": wavelengths,
        "steps_requested": steps,
        "steps_executed": [],
        "steps_skipped": {},
        "fallbacks": dict(plan["fallbacks"]),
        "warnings": list(plan["warnings"]),
        "geometry_estimate": plan.get("geometry_estimate") or {},
    }
    if gs:
        gs.message(
            "i.rsprep.suite: sensor={} ({}), level={}, {} bands".format(
                plan["sensor"],
                plan["sensor_evidence"],
                plan["product_level"]["product_level"],
                len(band_names),
            )
        )

    # ---- Ingest: read once into a single in-memory cube ----
    bands = []
    for p in disc["paths"]:
        arr, prof = _read_raster(p)
        bands.append(arr)
    if not bands:
        raise ValueError(
            "no readable raster bands found for input '{}'; check that the path "
            "exists and contains GeoTIFF/JP2/ENVI/HDF imagery or GRASS raster maps".format(
                scene_source
            )
        )
    shape = bands[0].shape[:2]
    cube = np.concatenate(
        [rc.resample_to_shape(b, shape) if b.shape[:2] != shape else b for b in bands],
        axis=-1,
    ).astype(np.float32)
    base_profile = prof
    prov["input_shape"] = list(cube.shape)
    # Read scene metadata once and reuse for geometry and calibration
    cal_meta = {}
    if disc["metadata"]:
        try:
            cal_meta = ra._read_simple_metadata(disc["metadata"])
        except Exception:
            cal_meta = {}
    geom = _geom_of(plan, options, explicit, cal_meta)
    prov["geometry"] = geom
    pixel_size = float(geom["pixel_size_m"])

    def note(step, detail=""):
        prov["steps_executed"].append({"step": step, "detail": detail})
        if gs:
            gs.message("i.rsprep.suite: {} {}".format(step, detail))

    # ---- 1. Metadata (geometry already resolved; write scene meta JSON) ----
    # Keep QA/report sidecars next to the GeoTIFF deliverables instead of
    # leaving them in the process working directory.
    target_dir = report_dir if report_dir is not None else (export_dir or "")

    def _report(name: str) -> str:
        return os.path.join(target_dir, name) if target_dir else name

    meta_json = _report(prefix + "_scene_meta.json")
    sensor_cfg = _report(prefix + "_sensor.json")
    scene_meta = dict(geom)
    scene_meta.update(
        {
            "sensor": plan["sensor"],
            "product_level": plan["product_level"]["product_level"],
            "date": (plan.get("geometry_estimate") or {}).get("sensing_time", "")[:10],
        }
    )
    rc.save_scene_meta(scene_meta, meta_json)
    rc.save_scene_meta(cfg, sensor_cfg)
    prov["sensor_config"] = sensor_cfg
    note(
        "meta",
        "sza={:.2f}, solar_az={:.2f}".format(
            geom["sza_deg"], geom["solar_azimuth_deg"]
        ),
    )

    # ---- 2. Radiometric calibration ----
    profile = plan.get("source_profile") or {}
    if "calibrate" in steps:
        if not plan["product_level"]["needs_calibration"]:
            prov["steps_skipped"]["calibrate"] = plan["product_level"]["reason"]
        else:
            nb = cube.shape[-1]
            cal = dict(profile.get("calibration") or {})
            for bname, entry in (cal_meta.get("calibration") or {}).items():
                cal.setdefault(bname, entry)
            gains = np.ones(nb, dtype=np.float64)
            offsets = np.zeros(nb, dtype=np.float64)
            quant = options.get("quantification", "") or None
            if quant is None and not any("gain" in cal.get(b, {}) for b in band_names):
                quant = profile.get("quantification") or cfg.get("quantification")
            for i, bname in enumerate(band_names):
                entry = cal.get(bname, {})
                if "gain" in entry:
                    gains[i] = float(entry["gain"])
                if "offset" in entry:
                    offsets[i] = float(entry["offset"])
            esun_vals = profile.get("esun") or [
                b.get("solar_irradiance") for b in cfg.get("bands", [])[:nb]
            ]
            esun = np.array([float(e or 0.0) for e in esun_vals[:nb]], dtype=np.float64)
            if any(e.get("mode") == "reflectance" for e in cal.values()):
                esun = None
            cube, _ = rc.calibrate_bands(
                cube,
                gains=gains,
                offsets=offsets,
                esun=esun,
                sza_deg=geom["sza_deg"],
                earth_sun_distance=geom["earth_sun_distance"],
                quantification=float(quant) if quant else None,
                saturation_dn=float(cfg.get("saturation_dn") or 65535.0),
                output="reflectance",
            )
            note(
                "calibrate",
                "quantification={}".format(quant or "metadata coefficients"),
            )

    # ---- 3. Cloud / shadow / snow / water QA ----
    qa_map = None
    if "cloud" in steps:
        ext_qa = None
        qa_path = options.get("qa_band", "").strip() or disc["qa_band"]
        if qa_path and os.path.isfile(qa_path):
            ext_qa = _read_raster(qa_path, shape)[0][..., 0]
        qa_type = options.get("qa_type", "auto")
        if qa_type == "auto":
            qa_type = disc.get("qa_type", "none") if ext_qa is not None else "none"
        qa_map, cloud, shadow, _snow = rc.classify_qa(
            cube,
            wavelengths,
            sza_deg=geom["sza_deg"],
            solar_azimuth_deg=geom["solar_azimuth_deg"],
            cloud_height_m=_opt_num(options, "cloud_height", 8000.0),
            pixel_size_m=pixel_size,
            qa_band=ext_qa,
            qa_type=qa_type,
            brightness_thr=0.28,
            whiteness_thr=0.22,
            cirrus_thr=_opt_num(options, "cirrus_thr", 0.012),
        )
        bad = cloud | shadow | (qa_map == rc.QA_CODES["cirrus"])
        cube = np.where((~bad)[..., None], cube, NODATA).astype(np.float32)
        prov["cloud_pct"] = round(100.0 * float(np.mean(cloud)), 2)
        prov["shadow_pct"] = round(100.0 * float(np.mean(shadow)), 2)
        note(
            "cloud",
            "cloud={:.1f}%, shadow={:.1f}%".format(
                prov["cloud_pct"], prov["shadow_pct"]
            ),
        )

    # ---- 4. Geometric correction (in-process where supported) ----
    if "geo" in steps:
        mode = None
        if flags.get("b") or cfg.get("bowtie"):
            mode = "bowtie"
        elif options.get("reference") and os.path.isfile(str(options["reference"])):
            mode = "align"
        elif options.get("rpc"):
            mode = "rpc"
        if mode == "bowtie":
            bt = cfg.get("bowtie") or {}
            cube = rc.bowtie_correct(
                cube, int(bt.get("scans", 10)), int(bt.get("overlap_pixels", 0))
            )
            note("geo", "bowtie")
        elif mode == "align":
            ref, _ = _read_raster(options["reference"], shape)
            ref_band = ref[..., 0]
            idx = next(
                (i for i, w in enumerate(wavelengths) if abs(w - 0.665) < 0.06), 0
            )
            dr, dc = rc.estimate_shift(
                ref_band, cube[..., min(idx, cube.shape[-1] - 1)]
            )
            coeffs = np.array([0.0, dr, dc], dtype=np.float64)
            cube = rc.warp_polynomial(cube, coeffs, 1, shape)
            note("geo", "phase-correlation shift dr={:.2f}, dc={:.2f}".format(dr, dc))
        elif mode == "rpc":
            prov["steps_skipped"]["geo"] = (
                "RPC orthorectification requires an external DEM and is not applied in the fused single-module chain"
            )
        else:
            prov["steps_skipped"]["geo"] = "no RPC/reference/bowtie geometry available"

    # ---- 5. Atmospheric correction ----
    atm_method = str(options.get("atm_method", "physical") or "physical")
    if atm_method == "auto":
        atm_method = "physical"
    wv_field = None
    aot_field = None
    atm_qa = None
    if "atmospheric" in steps:
        if not plan["product_level"]["needs_atmospheric"]:
            prov["steps_skipped"]["atmospheric"] = plan["product_level"]["reason"]
        else:
            _lut_cache = [None]

            def build_lut():
                if _lut_cache[0] is None:
                    na, nw, nz = qopts["lut_grid"]
                    grid_kw = (
                        {}
                        if quality == "research"
                        else {
                            "aot_grid": np.linspace(0.0, 2.0, na),
                            "wv_grid": np.linspace(0.0, 6.0, nw),
                            "elev_grid": np.linspace(0.0, 4000.0, nz),
                        }
                    )
                    _lut_cache[0] = pc.AtmosphericLUT.build(
                        wavelengths=wavelengths,
                        sza_deg=geom["sza_deg"],
                        vza_deg=geom["vza_deg"],
                        rel_az_deg=geom["rel_az_deg"],
                        ozone_du=geom["ozone_du"],
                        aerosol_model=geom["aerosol"],
                        **grid_kw,
                    )
                return _lut_cache[0]

            if atm_method == "physical":
                if not str(options.get("wv", "")).strip() and cfg.get("wv_capable"):
                    try:
                        wv_field, ok = pc.retrieve_water_vapor(
                            cube,
                            wavelengths,
                            build_lut(),
                            aot550=float(options.get("aot", 0.15) or 0.15),
                            elevation_m=geom["elevation_m"],
                            abs_um=float(cfg.get("wv_absorption_um") or 0.945),
                            win_left_um=float(
                                (cfg.get("wv_windows_um") or [0.865, 0.865])[0]
                            ),
                            win_right_um=float(
                                (cfg.get("wv_windows_um") or [0.865, 0.865])[1]
                            ),
                            iterations=int(qopts["apda_iterations"]),
                        )
                        med = float(np.nanmedian(wv_field[ok])) if np.any(ok) else 0.0
                        if not (0.05 <= med <= 6.5):
                            prov["fallbacks"]["wv"] = (
                                "retrieved {:.3f} out of range; using 2.0".format(med)
                            )
                            wv_field = None
                        else:
                            prov["wv_median_g_cm2"] = round(med, 4)
                            note(
                                "atmospheric",
                                "APDA water vapor median {:.3f} g/cm2".format(med),
                            )
                    except Exception as exc:
                        prov["fallbacks"]["wv"] = (
                            "APDA retrieval failed ({}); using 2.0".format(exc)
                        )
                        wv_field = None
                if wv_field is None:
                    wv_raw = str(options.get("wv", "")).strip()
                    wv_field = (
                        float(wv_raw)
                        if wv_raw and re.fullmatch(r"[-+]?\d+(\.\d+)?", wv_raw)
                        else 2.0
                    )
                if not str(options.get("aot", "")).strip():
                    try:
                        aot_field, dark, info = pc.retrieve_aot_ddv(
                            cube,
                            wavelengths,
                            build_lut(),
                            wv=wv_field,
                            elevation_m=geom["elevation_m"],
                            aerosol_model=geom["aerosol"],
                            ndvi_min=0.25,
                            smooth_sigma_px=25.0,
                        )
                        med = float(info.get("aot_median", 0.15))
                        if med > 0.85 or info.get("dark_count", 0) == 0:
                            prov["fallbacks"]["aot"] = (
                                "DDV dark-target assumption invalid ({} dark pixels, median {:.3f}); "
                                "using 0.15".format(info.get("dark_count", 0), med)
                            )
                            aot_field = None
                        else:
                            prov["aot550_median"] = round(med, 4)
                            note("atmospheric", "DDV AOT550 median {:.3f}".format(med))
                    except Exception as exc:
                        prov["fallbacks"]["aot"] = (
                            "DDV retrieval failed ({}); using 0.15".format(exc)
                        )
                        aot_field = None
                if aot_field is None:
                    aot_raw = str(options.get("aot", "")).strip()
                    aot_field = (
                        float(aot_raw)
                        if aot_raw and re.fullmatch(r"[-+]?\d+(\.\d+)?", aot_raw)
                        else 0.15
                    )

            cirrus_conf = None
            cirrus_flags = None
            cirrus_um = cfg.get("cirrus_um")
            if cirrus_um is not None and atm_method == "physical":
                for i, w in enumerate(wavelengths):
                    if abs(w - float(cirrus_um)) < 0.02 and i < cube.shape[-1]:
                        cirrus_conf, cirrus_flags = pc.cirrus_detect(
                            cube[..., i], t_low=0.010, t_high=0.030
                        )
                        break

            try:
                if atm_method == "physical":
                    cube, atm_qa = pc.physical_correct_cube(
                        cube,
                        wavelengths,
                        sza_deg=geom["sza_deg"],
                        vza_deg=geom["vza_deg"],
                        rel_az_deg=geom["rel_az_deg"],
                        ozone_du=geom["ozone_du"],
                        aerosol_model=geom["aerosol"],
                        lut=build_lut(),
                        aot=aot_field,
                        wv=wv_field,
                        elevation_m=geom["elevation_m"],
                        cirrus_conf=cirrus_conf,
                        cirrus_flags=cirrus_flags,
                        cloud_qa=qa_map,
                        adjacency=bool(flags.get("a")),
                        pixel_size_m=pixel_size,
                        sensor_altitude_m=geom["sensor_altitude_m"],
                        method="physical",
                    )
                else:
                    cube, atm_qa = pc.physical_correct_cube(
                        cube,
                        wavelengths,
                        sza_deg=geom["sza_deg"],
                        cloud_qa=qa_map,
                        method="quac",
                    )
                note("atmospheric", "method={}".format(atm_method))
            except Exception as exc:
                if atm_method == "physical":
                    prov["fallbacks"]["atm_method"] = (
                        "physical failed ({}); QUAC fallback".format(exc)
                    )
                    cube, atm_qa = pc.physical_correct_cube(
                        cube,
                        wavelengths,
                        sza_deg=geom["sza_deg"],
                        cloud_qa=qa_map,
                        method="quac",
                    )
                    note("atmospheric", "method=quac (fallback)")
                else:
                    raise

    # ---- 6. Topographic correction ----
    if "topo" in steps:
        dem_path = str(options.get("dem", "")).strip() or disc["dem"]
        if dem_path and os.path.isfile(dem_path):
            dem = _read_raster(dem_path, shape)[0][..., 0]
            cube = rc.topographic_correct(
                cube,
                dem,
                pixel_size_m=pixel_size,
                sza_deg=geom["sza_deg"],
                solar_azimuth_deg=geom["solar_azimuth_deg"],
                method=str(options.get("topo_method", "c") or "c"),
            ).astype(np.float32)
            note("topo", "method={}".format(options.get("topo_method", "c")))
        else:
            prov["steps_skipped"]["topo"] = "no DEM available"

    # ---- 7. Pansharpening ----
    if "pansharp" in steps:
        pan_path = str(options.get("pan", "")).strip() or disc["pan"]
        if pan_path and os.path.isfile(pan_path):
            pan = _read_raster(pan_path, shape)[0][..., 0]
            cube = rc.pansharp(
                cube,
                pan,
                method=str(options.get("pan_method", "hpf") or "hpf"),
                alpha=_opt_num(options, "alpha", 1.0),
                sigma=_opt_num(options, "sigma", 2.0),
            ).astype(np.float32)
            note("pansharp", "method={}".format(options.get("pan_method", "hpf")))
        else:
            prov["steps_skipped"]["pansharp"] = "no panchromatic band available"

    # ---- 8. Scientific quality control, high-definition delivery ----
    finite = np.isfinite(cube)
    valid_refl = finite & (cube > -9000.0)
    nonfinite_pct = round(100.0 * float(np.mean(~finite)), 4)
    negative_pct = round(100.0 * float(np.mean(valid_refl & (cube < 0.0))), 4)
    over_one_pct = round(100.0 * float(np.mean(valid_refl & (cube > 1.0))), 4)
    if qopts["clamp_reflectance"]:
        cube = np.where(finite & (cube >= 0.0), cube, NODATA).astype(np.float32)
    nodata_bands = [
        str(nm)
        for i, nm in enumerate(band_names)
        if float(np.mean(np.isfinite(cube[..., i]) & (cube[..., i] > -9000.0))) < 0.01
    ]
    radiometric_qc = {
        "nonfinite_pct": nonfinite_pct,
        "negative_pct": negative_pct,
        "over_one_pct": over_one_pct,
        "sanitized": bool(qopts["clamp_reflectance"]),
        "no_surface_signal_bands": nodata_bands,
        "note": (
            "strong absorption bands (e.g. 1.375 um cirrus) are reported as "
            "NODATA because atmospheric transmission is too low for valid "
            "surface reflectance inversion; they remain available for cirrus QA"
        ),
        "value_range": "physical surface reflectance (dimensionless, 0-1)",
    }

    qa_json = _report(prefix + "_qa.json")
    qa_html = _report(prefix + "_qa.html")
    qr_json = _report(prefix + "_quality_report.json")
    report = rc.scene_qa(cube, qa_map, aot_field, wv_field)
    report.update(
        {
            "sensor": plan["sensor"],
            "product_level": plan["product_level"]["product_level"],
            "source_group": (plan.get("source_scope") or {}).get("source_group"),
            "quality": quality,
            "radiometric_qc": radiometric_qc,
        }
    )
    rc.save_scene_meta(report, qa_json)
    write_qa_html(report, qa_html)
    note("qa", "valid={:.2f}%".format(report["valid_pixel_pct"]))

    crs_obj = base_profile.get("crs")
    crs_tag = (
        "EPSG:{}".format(crs_obj.to_epsg())
        if (
            crs_obj is not None
            and getattr(crs_obj, "to_epsg", None)
            and crs_obj.to_epsg()
        )
        else (str(crs_obj) if crs_obj is not None else "unknown")
    )
    transform = base_profile.get("transform")
    res_m = float(transform.a) if transform is not None else float(pixel_size)
    tags = {
        "PRODUCT": "surface_reflectance",
        "SENSOR": plan["sensor"],
        "SOURCE_GROUP": (plan.get("source_scope") or {}).get("source_group")
        or "generic",
        "PRODUCT_LEVEL": plan["product_level"]["product_level"],
        "MODALITY": plan.get("modality", "optical"),
        "QUALITY": quality,
        "ATM_METHOD": atm_method,
        "AOT550": (
            "{:.4f}".format(float(aot_field))
            if np.isscalar(aot_field)
            else "per_pixel_ddv"
        ),
        "WV_G_CM2": (
            "{:.4f}".format(float(wv_field))
            if np.isscalar(wv_field)
            else "per_pixel_apda"
        ),
        "OZONE_DU": "{:.1f}".format(geom["ozone_du"]),
        "AEROSOL_MODEL": geom["aerosol"],
        "SZA_DEG": "{:.3f}".format(geom["sza_deg"]),
        "VZA_DEG": "{:.3f}".format(geom["vza_deg"]),
        "REL_AZ_DEG": "{:.3f}".format(geom["rel_az_deg"]),
        "ELEVATION_M": "{:.1f}".format(geom["elevation_m"]),
        "PIXEL_SIZE_M": "{:.3f}".format(res_m),
        "CRS": crs_tag,
        "NODATA": NODATA,
        "UNITS": "dimensionless surface reflectance (0-1)",
        "SOFTWARE_VERSION": "1.0.0",
        "AUTHOR": "LanQi",
        "ORGANIZATION": "School of Gannan Normal University",
        "ADVISOR": "Associate Professor Wang Dehui from Gannan Normal University",
        "LICENSE": "GPL-2.0-or-later",
        "ACKNOWLEDGEMENT": "Thanks to Associate Professor Wang Dehui from Gannan Normal University for the guidance of this work.",
    }
    outputs = str(options.get("outputs", "both") or "both").strip().lower()
    do_export = bool(
        export_dir
        and not flags.get("d")
        and not flags.get("x")
        and outputs in ("both", "geotiff")
    )
    exported = (
        write_geotiffs(
            cube,
            prefix,
            band_names,
            export_dir,
            base_profile,
            tags=tags,
            wavelengths=wavelengths,
            quality=quality,
        )
        if do_export
        else []
    )
    actual_spec = _probe_output_spec(exported, cube.shape, qopts, res_m, crs_tag)
    quality_report = {
        "quality": quality,
        "source_scope": plan.get("source_scope") or {},
        "sensor": plan["sensor"],
        "source_group": tags["SOURCE_GROUP"],
        "modality": plan.get("modality", "optical"),
        "product_level": plan["product_level"]["product_level"],
        "geometry": geom,
        "atmosphere": {
            "method": atm_method,
            "aot550": (
                "{:.4f}".format(float(aot_field))
                if np.isscalar(aot_field)
                else "per_pixel_ddv"
            ),
            "wv_g_cm2": (
                "{:.4f}".format(float(wv_field))
                if np.isscalar(wv_field)
                else "per_pixel_apda"
            ),
            "ozone_du": geom["ozone_du"],
            "aerosol_model": geom["aerosol"],
        },
        "radiometric_qc": radiometric_qc,
        "output_spec": actual_spec,
        "qa": report,
        "steps_executed": prov["steps_executed"],
        "steps_skipped": prov["steps_skipped"],
        "fallbacks": prov["fallbacks"],
        "software": "GRASS i.rsprep.suite 1.0.0",
        "author": "LanQi",
        "advisor": "Associate Professor Wang Dehui from Gannan Normal University",
    }
    rc.save_scene_meta(quality_report, qr_json)
    prov["scene_meta"] = meta_json
    prov["qa_json"] = qa_json
    prov["qa_html"] = qa_html
    prov["quality_report"] = qr_json
    prov["qa_report"] = report
    prov["radiometric_qc"] = radiometric_qc
    prov["output_spec"] = quality_report["output_spec"]
    prov["final_bands"] = ["{}_{}".format(prefix, b) for b in band_names]

    if exported:
        prov["exported_geotiffs"] = exported

    if write_grass and gs and not flags.get("d") and outputs in ("both", "grass"):
        try:
            import_grass_bands(
                cube, prov["final_bands"], base_profile, exported or None, gs
            )
        except Exception as exc:
            prov["warnings"].append("GRASS raster write skipped: {}".format(exc))

    return {
        "cube": cube,
        "band_names": band_names,
        "wavelengths": wavelengths,
        "profile": base_profile,
        "qa_map": qa_map,
        "aot": aot_field,
        "wv": wv_field,
        "prov": prov,
        "qa_json": qa_json,
        "qa_html": qa_html,
        "exported": exported,
    }
