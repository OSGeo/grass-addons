#!/usr/bin/env python3
############################################################################
#
# MODULE:       i.rsprep.suite
# AUTHOR(S):    LanQi
# ORGANIZATION: School of Gannan Normal University
# ADVISOR:      Associate Professor Wang Dehui from Gannan Normal University
# PURPOSE:      Integrated full-chain optical remote-sensing preprocessing suite: one command accepts raw data, automatically adapts CRS (creating a temporary GRASS project...
# VERSION:      1.0.0
# COPYRIGHT:    (C) 2026 LanQi (School of Gannan Normal University）
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
# LICENSE:      GPL-2.0-or-later (see LICENSE)
#
############################################################################
# %module
# % label: Unified full-chain optical remote-sensing preprocessing suite for GRASS GIS
# % description: Integrated full-chain optical remote-sensing preprocessing suite: one command accepts raw data, automatically adapts CRS (creating a temporary GRASS project and reprojecting deliverables when needed), detects sensor/metadata/geometry, and delivers calibrated, masked, corrected and QA-verified GeoTIFF products with zero manual intervention.
# % keyword: imagery
# % keyword: atmospheric correction
# % keyword: workflow
# % keyword: preprocessing
# % keyword: surface reflectance
# %end
# %flag
# % key: d
# % label: Build automatic provenance plan only
# % description: Dry run: build the automatic provenance plan without executing the chain
# % guisection: Execution
# %end
# %flag
# % key: a
# % label: Apply atmospheric adjacency deconvolution
# % description: Apply atmospheric adjacency deconvolution
# % guisection: Atmospheric
# %end
# %flag
# % key: b
# % label: Force MODIS bowtie correction
# % description: Force MODIS-style bowtie geometric correction
# % guisection: Processing
# %end
# %flag
# % key: x
# % label: Skip final GeoTIFF export
# % description: Skip exporting final GeoTIFF deliverables
# % guisection: Output
# %end
# %flag
# % key: k
# % label: Keep temporary GRASS Location
# % description: Keep the temporary GRASS Location created for CRS adaptation
# % guisection: CRS
# %end
# %option
# % key: input
# % type: string
# % key_desc: name
# % required: yes
# % multiple: yes
# % label: Input imagery path or GRASS raster
# % description: Data directory, single GeoTIFF, band file list, or semicolon-separated scenes
# % guisection: Input
# %end
# %option
# % key: output
# % type: string
# % key_desc: name
# % required: yes
# % label: Result directory or GRASS map prefix
# % description: Result directory or GRASS map prefix
# % guisection: Output
# %end
# %option
# % key: target_crs
# % type: string
# % key_desc: name
# % required: no
# % label: Target CRS for delivered GeoTIFFs
# % description: CRS of delivered GeoTIFFs: session (default), source, or EPSG:xxxx
# % answer: session
# % guisection: CRS
# %end
# %option
# % key: resampling
# % type: string
# % required: no
# % options: bilinear,nearest,cubic,average
# % label: Resampling method for reprojection
# % description: Resampling method when reprojecting deliverables
# % descriptions: bilinear;bilinear interpolation;nearest;nearest neighbor;cubic;cubic convolution;average;average resampling
# % answer: bilinear
# % guisection: CRS
# %end
# %option
# % key: sensor
# % type: string
# % key_desc: name
# % required: no
# % label: Sensor preset override
# % description: Optional sensor preset override (default: auto-detect)
# % answer: auto
# % guisection: Sensor
# %end
# %option
# % key: steps
# % type: string
# % key_desc: list
# % required: no
# % label: Comma-separated step override
# % description: Optional comma-separated step override
# % guisection: Execution
# %end
# %option
# % key: atm_method
# % type: string
# % required: no
# % options: physical,quac,auto
# % label: Atmospheric correction method
# % description: Atmospheric correction method
# % descriptions: physical;6S/MODTRAN-style physical atmospheric correction;quac;QUAC scene adaptive correction;auto;automatic method selection
# % answer: physical
# % guisection: Atmospheric
# %end
# %option
# % key: dem
# % type: string
# % key_desc: name
# % required: no
# % label: External DEM file or GRASS raster
# % description: Optional external DEM file or GRASS raster override
# % guisection: Input
# %end
# %option
# % key: reference
# % type: string
# % key_desc: name
# % required: no
# % label: Reference image for geometric alignment
# % description: Optional reference image for geometric alignment
# % guisection: Input
# %end
# %option
# % key: rpc
# % type: string
# % key_desc: name
# % required: no
# % label: RPC00B file for orthorectification
# % description: Optional RPC00B file for orthorectification
# % guisection: Input
# %end
# %option
# % key: pan
# % type: string
# % key_desc: name
# % required: no
# % label: Panchromatic band override
# % description: Optional panchromatic band override
# % guisection: Input
# %end
# %option
# % key: qa_band
# % type: string
# % key_desc: name
# % required: no
# % label: SCL/BQA quality band override
# % description: Optional SCL/BQA/quality band override
# % guisection: Input
# %end
# %option
# % key: export_dir
# % type: string
# % key_desc: name
# % required: no
# % label: Explicit client delivery directory
# % description: Optional explicit client delivery directory
# % guisection: Output
# %end
# %option
# % key: provenance
# % type: string
# % key_desc: name
# % required: no
# % label: Provenance JSON path
# % description: Optional provenance JSON path
# % guisection: Output
# %end
# %option
# % key: quantification
# % type: double
# % required: no
# % label: DN quantization divisor override
# % description: Optional DN quantization divisor override
# % guisection: Input
# %end
# %option
# % key: sza
# % type: double
# % required: no
# % label: Solar zenith angle (degrees)
# % description: Solar zenith angle override (degrees)
# % guisection: Atmospheric
# %end
# %option
# % key: solar_az
# % type: double
# % required: no
# % label: Solar azimuth angle (degrees)
# % description: Solar azimuth angle override (degrees)
# % guisection: Atmospheric
# %end
# %option
# % key: wv
# % type: string
# % key_desc: value
# % required: no
# % label: Column water vapour raster or constant
# % description: Column water vapor raster or constant (empty = auto-retrieve)
# % guisection: Atmospheric
# %end
# %option
# % key: aot
# % type: string
# % key_desc: value
# % required: no
# % label: AOT550 raster or constant
# % description: AOT550 raster or constant (empty = auto-retrieve with DDV fallback)
# % guisection: Atmospheric
# %end
# %option
# % key: quality
# % type: string
# % required: no
# % options: fast,standard,research
# % label: Precision and output quality profile
# % description: Precision and output quality profile (research = lossless float32, dense LUT, scientific QC report)
# % descriptions: fast;fast LUT grid for large archives;standard;balanced accuracy profile;research;lossless float32 dense LUT and scientific QC report
# % answer: research
# % guisection: Quality
# %end
# %option
# % key: outputs
# % type: string
# % required: no
# % options: both,geotiff,grass
# % label: Delivery targets
# % description: Delivery targets: both = GeoTIFF + GRASS raster, geotiff = GeoTIFF only (lightest I/O), grass = GRASS raster only
# % descriptions: both;GeoTIFF plus GRASS raster;geotiff;GeoTIFF only (lightest I/O);grass;GRASS raster only
# % answer: both
# % guisection: Output
# %end

import datetime as dt
import glob
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Optional third-party and internal libraries are imported only after
# gs.parser() so that --help and --interface-description work even when
# scipy is not installed in the calling Python environment.
gs = None
fusion = None
ra = None
crs_util = None
rc = None

EXPLICIT_ENV = "RSPREP_EXPLICIT_OPTIONS"


def _load_runtime():
    """Load GRASS and optional dependencies after the interface is parsed."""
    global gs, fusion, ra, crs_util, rc
    import grass.script as gs

    for dep in ("numpy", "scipy", "rasterio"):
        try:
            __import__(dep)
        except ImportError:
            gs.fatal(
                _(
                    "Optional dependency '{}' is required by i.rsprep.suite. "
                    "Install it with 'pip install numpy scipy rasterio' and retry."
                ).format(dep)
            )
    try:
        import rsprep_auto as auto
        import rsprep_core as core
        import rsprep_crs as crs_mod
        import rsprep_fusion as fusion_mod
    except ImportError as exc:
        gs.fatal(_("Cannot load i.rsprep.suite libraries: {}").format(exc))
    ra = auto
    rc = core
    crs_util = crs_mod
    fusion = fusion_mod
    # Make the GDAL VRT schema discoverable before any GDAL call in older
    # GRASS sessions opened without GDAL_DATA configured.
    fusion._ensure_gdal_data()


def _explicit_options():
    got = {a.split("=", 1)[0].lstrip("-") for a in sys.argv[1:] if "=" in a}
    env = os.environ.get(EXPLICIT_ENV, "")
    if env:
        got.update(x.strip() for x in env.split(",") if x.strip())
    return got


def _prefix_from_dir(path: str) -> str:
    base = os.path.basename(os.path.normpath(path)) or "scene"
    return "suite_" + re.sub(r"[^A-Za-z0-9_.]", "_", base).strip("._")[:40]


def _split_scenes(raw: str):
    raw = str(raw or "").strip()
    if os.path.isdir(raw) or os.path.isfile(raw):
        return [raw]
    groups = [g.strip() for g in raw.split(";") if g.strip()]
    return groups or [raw]


def _collect_paths(raw: str):
    out = []
    for scene in _split_scenes(raw):
        if os.path.isdir(scene):
            out.extend(ra.discover_scene(scene).get("paths", []))
        elif os.path.isfile(scene):
            out.append(scene)
        else:
            out.extend(p for p in re.split(r"[,\s]+", scene) if os.path.isfile(p))
    return out


def _manifest_info(export_dir: str, adaptation: dict) -> None:
    path = os.path.join(export_dir, "manifest.json")
    if not os.path.isfile(path):
        return
    try:
        data = rc.load_scene_meta(path)
    except Exception:
        return
    data["crs_adaptation"] = adaptation
    data["engine"] = "i.rsprep.suite (fused)"
    data["about"] = rc.about_info()
    reprojected = (adaptation or {}).get("reprojected_files") or []
    if reprojected and os.path.isfile(reprojected[0]):
        # Reprojection changes CRS, grid size and pixel resolution; refresh the
        # declared output_spec from the actual delivered GeoTIFF so that
        # manifest.json and *_quality_report.json never contradict the files.
        try:
            actual = fusion.probe_geotiff_spec(reprojected[0])
            spec = dict(data.get("output_spec") or {})
            spec.update(actual)
            data["output_spec"] = spec
            for qr in glob.glob(os.path.join(export_dir, "*_quality_report.json")):
                try:
                    qdata = rc.load_scene_meta(qr)
                    qspec = dict(qdata.get("output_spec") or {})
                    qspec.update(actual)
                    qdata["output_spec"] = qspec
                    rc.save_scene_meta(qdata, qr)
                except Exception:
                    pass
        except Exception:
            pass
    data["generated_at"] = dt.datetime.now().isoformat(timespec="seconds")
    rc.save_scene_meta(data, path)


def _execute(options, flags, explicit):
    out = options["output"].strip()
    is_dir = os.path.isdir(out) or ra.looks_like_path(out)
    if is_dir:
        export_dir = options.get("export_dir", "").strip() or out
        prefix = _prefix_from_dir(export_dir)
    else:
        prefix = out
        export_dir = options.get("export_dir", "").strip() or (out + "_results")
    os.makedirs(export_dir, exist_ok=True)

    scenes = _split_scenes(options["input"])
    results = []
    all_provs = []
    meta_files = []
    for idx, src in enumerate(scenes):
        scene_prefix = prefix if len(scenes) == 1 else "{}_s{}".format(prefix, idx + 1)
        res = fusion.fused_scene(
            src,
            options,
            flags,
            explicit,
            scene_prefix,
            scene_idx=idx,
            total_scenes=len(scenes),
            gs=gs,
            export_dir=export_dir if len(scenes) == 1 else None,
            write_grass=True,
            report_dir=export_dir,
        )
        results.append(res)
        all_provs.append(res["prov"])
        meta_files += [
            res["qa_json"],
            res["qa_html"],
            res["prov"].get("quality_report"),
            res["prov"].get("sensor_config"),
            res["prov"].get("scene_meta"),
        ]

    final_tifs = []
    if len(results) == 1:
        final_tifs = results[0]["exported"]
    else:
        # Multi-scene: mosaic the fused cubes in-memory and export one seamless cube
        cube = results[0]["cube"]
        names = results[0]["band_names"]
        profile = results[0]["profile"]
        for other in results[1:]:
            h = min(cube.shape[0], other["cube"].shape[0])
            w = min(cube.shape[1], other["cube"].shape[1])
            cube, other_cube = cube[:h, :w], other["cube"][:h, :w]
            cube = rc.mosaic_bands(
                [cube, other_cube],
                method=str(options.get("mosaic_method", "feather") or "feather"),
            )
        final_tifs = fusion.write_geotiffs(
            cube,
            prefix + "_mosaic",
            names,
            export_dir,
            profile,
            quality=str(options.get("quality", "research") or "research"),
        )

    prov_file = options.get("provenance", "").strip() or os.path.join(
        export_dir, prefix + "_provenance.json"
    )
    combined = {
        "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
        "engine": "fused",
        "plugin": rc.about_info(),
        "auto_mode": any(ra.looks_like_path(s) for s in scenes),
        "sensor": all_provs[-1]["sensor"],
        "source_scope": all_provs[-1].get("source_scope") or {},
        "quality": all_provs[-1].get("quality", "research"),
        "output_spec": all_provs[-1].get("output_spec") or {},
        "radiometric_qc": all_provs[-1].get("radiometric_qc") or {},
        "steps_executed": all_provs[-1]["steps_executed"],
        "steps_skipped": all_provs[-1]["steps_skipped"],
        "fallbacks": all_provs[-1]["fallbacks"],
        "warnings": all_provs[-1]["warnings"],
        "geometry": all_provs[-1]["geometry"],
        "scenes": all_provs,
        "final_bands": all_provs[-1]["final_bands"],
        "dry_run": bool(flags.get("d")),
    }
    rc.save_scene_meta(combined, prov_file)

    manifest = {
        "sensor": all_provs[-1]["sensor"],
        "source_scope": all_provs[-1].get("source_scope") or {},
        "source_group": (all_provs[-1].get("source_scope") or {}).get("source_group"),
        "product_level": all_provs[-1]["product_level"],
        "band_names": all_provs[-1]["band_names"],
        "wavelengths_um": all_provs[-1]["wavelengths_um"],
        "modality": all_provs[-1].get("modality", "optical"),
        "quality": all_provs[-1].get("quality", "research"),
        "output_spec": all_provs[-1].get("output_spec") or {},
        "radiometric_qc": all_provs[-1].get("radiometric_qc") or {},
        "exported_geotiffs": final_tifs,
        "reports": [p for p in meta_files + [prov_file] if p and os.path.isfile(p)],
        "fallbacks": all_provs[-1]["fallbacks"],
        "warnings": all_provs[-1]["warnings"],
        "engine": "i.rsprep.suite (fused)",
        "about": rc.about_info(),
        "generated_at": combined["timestamp"],
    }
    if export_dir and not flags.get("d") and not flags.get("x"):
        rc.save_scene_meta(manifest, os.path.join(export_dir, "manifest.json"))
    gs.message(
        "i.rsprep.suite: {} scene(s), fused engine, {} final bands, "
        "export_dir={}, dry_run={}".format(
            len(scenes),
            len(all_provs[-1]["final_bands"]),
            export_dir or "-",
            bool(flags.get("d")),
        )
    )
    return export_dir


def main():
    import grass.script as gs

    options, flags = gs.parser()
    _load_runtime()
    explicit = _explicit_options()
    # Inside a temporary-location child session: never recurse.
    if os.environ.get(crs_util.TEMP_RUN_ENV) == "1" or flags.get("d"):
        try:
            _execute(options, flags, explicit)
        except (ValueError, FileNotFoundError, RuntimeError, OSError) as exc:
            gs.fatal("i.rsprep.suite: {}".format(exc))
        return 0

    out = options["output"].strip()
    is_dir = os.path.isdir(out) or ra.looks_like_path(out)
    export_dir = (
        (options.get("export_dir", "").strip() or out)
        if is_dir
        else (options.get("export_dir", "").strip() or (out + "_results"))
    )
    target = options.get("target_crs", "session") or "session"
    ses_crs = crs_util.current_session_crs()
    low_target = target.strip().lower()
    if (
        low_target not in ("session", "source", "data", "input", "native")
        and crs_util.parse_crs_ref(target, ses_crs, None) is None
    ):
        gs.fatal(
            "i.rsprep.suite: invalid target_crs='{}'. "
            "Use 'session', 'source', or 'EPSG:xxxx'.".format(target)
        )
    paths = _collect_paths(options["input"])
    if not paths:
        gs.fatal(
            "i.rsprep.suite: no readable raster input found for '{}'. "
            "Provide an existing directory of GeoTIFF/JP2/ENVI files, a raster "
            "file path, or existing GRASS raster map names.".format(options["input"])
        )
    meta_path = None
    for scene in _split_scenes(options["input"]):
        meta_path = ra.discover_scene(scene).get("metadata")
        if meta_path:
            break
    src_crs = crs_util.detect_input_crs(paths, meta_path)

    adaptation = {
        "source_crs": src_crs.get("source"),
        "source_epsg": src_crs.get("epsg"),
        "session_epsg": ses_crs.get("epsg"),
        "target_crs": target,
        "temp_location": None,
        "reprojected_files": [],
    }
    need_temp = crs_util.temp_location_needed(src_crs, ses_crs, target)
    if need_temp:
        tag = _prefix_from_dir(export_dir)
        try:
            loc = crs_util.create_temp_location(src_crs, tag=tag)
        except RuntimeError as exc:
            gs.fatal(
                "i.rsprep.suite: cannot create temporary GRASS Location for "
                "source CRS (EPSG:{}): {}. Set RSPREP_GRASS_EXE to the GRASS "
                "launcher if it is not on PATH.".format(src_crs.get("epsg"), exc)
            )
        adaptation["temp_location"] = loc
        adaptation["temp_location_epsg"] = src_crs.get("epsg")
        gs.message(
            "i.rsprep.suite: CRS mismatch (source EPSG:{} vs session EPSG:{}); "
            "created temporary location {}".format(
                src_crs.get("epsg"), ses_crs.get("epsg"), loc
            )
        )
        try:
            child_flags = [k for k in ("a", "b", "x") if flags.get(k)]
            env = {EXPLICIT_ENV: ",".join(sorted(explicit))}
            code = crs_util.run_in_temp_location(
                "i.rsprep.suite", dict(options), child_flags, loc, extra_env=env
            )
            if code != 0:
                raise RuntimeError(
                    "fused chain failed in temporary location (exit code {}); "
                    "see the messages above for the failing step".format(code)
                )
            dst_crs = crs_util.parse_crs_ref(target, ses_crs, src_crs)
            if dst_crs is not None and target.strip().lower() not in (
                "source",
                "data",
                "input",
                "native",
            ):
                adaptation["reprojected_files"] = crs_util.reproject_deliverables(
                    export_dir,
                    dst_crs,
                    resampling=str(options.get("resampling", "bilinear") or "bilinear"),
                )
                gs.message(
                    "i.rsprep.suite: reprojected {} deliverables to {}".format(
                        len(adaptation["reprojected_files"]), target
                    )
                )
        except (ValueError, FileNotFoundError, RuntimeError, OSError) as exc:
            gs.fatal("i.rsprep.suite: {}".format(exc))
        finally:
            if not flags.get("k"):
                crs_util.cleanup_temp_location(loc)
        _manifest_info(export_dir, adaptation)
        return 0

    try:
        _execute(options, flags, explicit)
    except (ValueError, FileNotFoundError, RuntimeError, OSError) as exc:
        gs.fatal("i.rsprep.suite: {}".format(exc))
    dst_crs = crs_util.parse_crs_ref(target, ses_crs, src_crs)
    if (
        dst_crs is not None
        and not crs_util.crs_equal(src_crs, dst_crs)
        and target.strip().lower() not in ("source", "data", "input", "native")
    ):
        adaptation["reprojected_files"] = crs_util.reproject_deliverables(
            export_dir,
            dst_crs,
            resampling=str(options.get("resampling", "bilinear") or "bilinear"),
        )
    _manifest_info(export_dir, adaptation)
    return 0


if __name__ == "__main__":
    sys.exit(main())
