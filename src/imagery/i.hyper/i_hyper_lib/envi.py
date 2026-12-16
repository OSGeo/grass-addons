#!/usr/bin/env python3
"""
Generic ENVI (.hdr + .bsq/.bil/.bip) -> GRASS

- Imports any ENVI-labelled hyperspectral cube described by a plain text
  ENVI header file: all geometry, interleave, data type and spectral
  metadata are taken from the `.hdr`, nothing is hard-coded for a sensor
- Band-sequential (BSQ) cubes with no header offset are streamed straight
  into the 3D raster with r3.in.bin, so arbitrarily large files import
  without holding a cube in memory
- BIL, BIP and offset cubes are read band by band through a numpy memmap
- Writes a full 3D raster (bands in Z) and per-band composites
- The header nodata key (`data ignore value`) is written as NULL
"""

import os
import re
import uuid
import warnings

import numpy as np
import grass.script as gs
import grass.script.array as garray
from grass.pygrass.modules import Module

from hyper_meta import HyperMetadata

COMPOSITES = {
    "rgb": [660.0, 572.0, 478.0],
    "cir": [848.0, 660.0, 572.0],
    "swir_agriculture": [848.0, 1653.0, 660.0],
    "swir_geology": [2200.0, 848.0, 572.0],
}

# ENVI data type code -> (numpy type, bytes per cell, is integer, is signed)
ENVI_DATA_TYPES = {
    1: ("uint8", 1, True, False),
    2: ("int16", 2, True, True),
    3: ("int32", 4, True, True),
    4: ("float32", 4, False, True),
    5: ("float64", 8, False, True),
    12: ("uint16", 2, True, False),
    13: ("uint32", 4, True, False),
    14: ("int64", 8, True, True),
    15: ("uint64", 8, True, False),
}

BINARY_SUFFIXES = (".bsq", ".bil", ".bip", ".img", ".dat", ".raw", ".bin")

_KEY_RE = re.compile(r"(?m)^[ \t]*([A-Za-z][\w \t./()+-]*?)[ \t]*=[ \t]*")

# -------------------------- helpers --------------------------


def _require(cond, msg):
    if not cond:
        gs.fatal(msg)


def _temp_name(prefix):
    return f"tmp_{prefix}_{uuid.uuid4().hex[:8]}"


def _write_float_raster(name, data_2d_float32):
    arr = garray.array(dtype=np.float32)
    arr[...] = np.asarray(data_2d_float32, dtype=np.float32)
    arr.write(mapname=name, null="nan", overwrite=True)
    return name


def _find_nearest_band_1based(target_nm, wavelengths_nm):
    return int(np.argmin(np.abs(np.asarray(wavelengths_nm, dtype=float) - target_nm)))


# -------------------------- header parsing --------------------------


def _normalize_key(key):
    return " ".join(key.split()).lower()


def parse_envi_header_text(text):
    """Parse ENVI header text into a dict of raw string values.

    Brace-delimited values are returned without their braces, so a
    continuation line that happens to contain '=' cannot be mistaken for a
    new key.
    """
    items = {}
    pos = 0
    end_of_text = len(text)
    while True:
        match = _KEY_RE.search(text, pos)
        if not match:
            break
        key = _normalize_key(match.group(1))
        start = match.end()
        if start < end_of_text and text[start] == "{":
            close = text.find("}", start)
            if close == -1:
                items[key] = text[start + 1 :].strip()
                break
            items[key] = text[start + 1 : close].strip()
            pos = close + 1
        else:
            line_end = text.find("\n", start)
            if line_end == -1:
                line_end = end_of_text
            items[key] = text[start:line_end].strip()
            pos = line_end
    return items


def _get_int(items, key, default=None):
    raw = items.get(key)
    if raw is None or raw == "":
        return default
    try:
        return int(float(raw))
    except ValueError:
        gs.fatal(f"ENVI header key '{key}' is not a number: '{raw}'")


def _get_float(items, key, default=None):
    raw = items.get(key)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError:
        gs.fatal(f"ENVI header key '{key}' is not a number: '{raw}'")


def _get_str_list(items, key):
    raw = items.get(key)
    if raw is None:
        return None
    return [part.strip() for part in raw.split(",")]


def _get_float_list(items, key):
    parts = _get_str_list(items, key)
    if parts is None:
        return None
    values = []
    for part in parts:
        if part == "":
            continue
        try:
            values.append(float(part))
        except ValueError:
            gs.fatal(f"ENVI header key '{key}' contains a non-numeric entry: '{part}'")
    return values


def _parse_map_info(items):
    """Return the north-up map grid described by 'map info', or None."""
    parts = _get_str_list(items, "map info")
    if not parts:
        return None
    if len(parts) < 7:
        gs.warning("ENVI header 'map info' is too short to define a map grid.")
        return None

    projection = parts[0]
    named = {}
    positional = []
    for part in parts[1:]:
        if "=" in part:
            name, _, value = part.partition("=")
            named[_normalize_key(name)] = value.strip()
        else:
            positional.append(part)

    try:
        grid = [float(value) for value in positional[:6]]
    except (IndexError, ValueError) as error:
        gs.fatal(f"Cannot read the ENVI header 'map info' field: {error}")
    if len(grid) < 6:
        gs.fatal("The ENVI header 'map info' field has too few numeric values.")
    ref_x, ref_y, ref_east, ref_north = grid[0], grid[1], grid[2], grid[3]
    ewres, nsres = abs(grid[4]), abs(grid[5])

    rotation = named.get("rotation")
    if rotation is not None:
        try:
            rotation_value = float(rotation)
        except ValueError:
            rotation_value = 0.0
        if abs(rotation_value) > 1e-9:
            gs.fatal(
                "The ENVI header declares a rotated map grid "
                f"(rotation={rotation}). Only north-up grids can be imported; "
                "resample the product to a north-up grid first."
            )

    zone = None
    hemisphere = None
    datum = None
    rest = positional[6:]
    if projection.upper().startswith("UTM") and len(rest) >= 2:
        try:
            zone = int(float(rest[0]))
        except ValueError:
            zone = None
        hemisphere = rest[1]
        rest = rest[2:]
    if rest:
        datum = rest[0]

    return {
        "projection": projection,
        "ref_x": ref_x,
        "ref_y": ref_y,
        "ref_east": ref_east,
        "ref_north": ref_north,
        "ewres": ewres,
        "nsres": nsres,
        "zone": zone,
        "hemisphere": hemisphere,
        "datum": datum,
        "units": named.get("units"),
    }


def _wavelength_scale(items, wavelengths):
    """Return the factor converting header wavelengths to nanometres."""
    units = (items.get("wavelength units") or "").strip().lower()
    if units in ("nanometers", "nanometres", "nm"):
        return 1.0
    if units in ("micrometers", "micrometres", "um", "µm", "microns"):
        return 1000.0
    if units in ("", "unknown"):
        if wavelengths and max(wavelengths) < 100.0:
            gs.warning(
                "ENVI header gives no wavelength units; values below 100 are "
                "read as micrometres."
            )
            return 1000.0
        return 1.0
    gs.warning(f"Unknown ENVI wavelength units '{units}'; values are read as given.")
    return 1.0


def _srid_from_wkt(wkt):
    """Return (SRID, CRS name) read from an ENVI 'coordinate system string'."""
    if not wkt:
        return None, None
    try:
        return _identify_srs(wkt)
    except (ImportError, RuntimeError, TypeError, ValueError) as error:
        gs.debug(f"Cannot interpret 'coordinate system string': {error}")
        return None, None


def _identify_srs(wkt):
    """Identify a WKT string as an authority code, a name, or neither."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from osgeo import osr

        srs = osr.SpatialReference()
        if srs.SetFromUserInput(wkt) != 0:
            return None, None
        srs.AutoIdentifyEPSG()
        code = srs.GetAuthorityCode(None)
        if code:
            authority = srs.GetAuthorityName(None) or "EPSG"
            return f"{authority.upper()}:{code}", srs.GetName()
        # ENVI headers often carry ESRI-style WKT, which AutoIdentifyEPSG
        # does not recognise but which FindMatches still resolves.
        for candidate, confidence in srs.FindMatches():
            code = candidate.GetAuthorityCode(None)
            if code and confidence >= 90:
                authority = candidate.GetAuthorityName(None) or "EPSG"
                return f"{authority.upper()}:{code}", candidate.GetName()
        return None, srs.GetName()


def _srid_from_header(items, map_info):
    """Best-effort SRID for the header, as 'EPSG:<code>' or a description."""
    srid, name = _srid_from_wkt(items.get("coordinate system string"))
    if srid:
        return srid

    if map_info:
        projection = (map_info["projection"] or "").upper()
        datum = (map_info["datum"] or "").upper().replace("-", "").replace("_", "")
        zone = map_info["zone"]
        hemisphere = (map_info["hemisphere"] or "").upper()
        if projection.startswith("UTM") and zone and datum.startswith("WGS84"):
            base = 32600 if hemisphere.startswith("N") else 32700
            return f"EPSG:{base + zone}"
        if projection.startswith("GEOGRAPHIC") and datum.startswith("WGS84"):
            return "EPSG:4326"
        return name or map_info["projection"]
    return name


def resolve_envi_pair(path_like):
    """Return (header path, binary path) for an ENVI dataset."""
    if os.path.isdir(path_like):
        try:
            names = sorted(os.listdir(path_like))
        except OSError as error:
            gs.fatal(f"Cannot read folder '{path_like}': {error}")
        headers = [n for n in names if n.lower().endswith(".hdr")]
        if not headers:
            gs.fatal(f"No ENVI header (.hdr) found in folder '{path_like}'.")
        if len(headers) > 1:
            gs.fatal(
                f"Folder '{path_like}' holds {len(headers)} ENVI headers; "
                "give the .hdr or the binary file to import."
            )
        path_like = os.path.join(path_like, headers[0])

    if not os.path.exists(path_like):
        gs.fatal(f"Input file does not exist: '{path_like}'")

    base, suffix = os.path.splitext(path_like)
    if suffix.lower() == ".hdr":
        hdr_path = path_like
        candidates = [base] + [base + ext for ext in BINARY_SUFFIXES]
        candidates += [base + ext.upper() for ext in BINARY_SUFFIXES]
        for candidate in candidates:
            if candidate != hdr_path and os.path.isfile(candidate):
                return hdr_path, candidate
        gs.fatal(
            f"No ENVI binary file found next to header '{hdr_path}'. "
            "Expected the header name without .hdr, or with a "
            ".bsq/.bil/.bip/.img/.dat suffix."
        )

    bin_path = path_like
    for candidate in (
        path_like + ".hdr",
        base + ".hdr",
        path_like + ".HDR",
        base + ".HDR",
    ):
        if os.path.isfile(candidate):
            return candidate, bin_path
    gs.fatal(
        f"No ENVI header found for '{bin_path}'. Expected "
        f"'{os.path.basename(bin_path)}.hdr' or "
        f"'{os.path.basename(base)}.hdr' in the same folder."
    )


def read_envi_header(path_like):
    """Read an ENVI dataset description from its header file."""
    hdr_path, bin_path = resolve_envi_pair(path_like)
    try:
        with open(hdr_path, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError as error:
        gs.fatal(f"Cannot read ENVI header '{hdr_path}': {error}")

    if not text.lstrip().upper().startswith("ENVI"):
        gs.fatal(f"'{hdr_path}' does not start with the ENVI header keyword.")

    items = parse_envi_header_text(text)

    samples = _get_int(items, "samples")
    lines = _get_int(items, "lines")
    bands = _get_int(items, "bands")
    _require(
        samples and lines and bands,
        f"ENVI header '{hdr_path}' lacks samples, lines or bands.",
    )
    _require(
        min(samples, lines, bands) > 0,
        f"ENVI header '{hdr_path}' declares a zero-sized cube.",
    )

    data_type = _get_int(items, "data type")
    _require(data_type is not None, f"ENVI header '{hdr_path}' lacks 'data type'.")
    if data_type not in ENVI_DATA_TYPES:
        gs.fatal(
            f"ENVI data type {data_type} is not supported for import "
            f"(supported: {', '.join(str(k) for k in sorted(ENVI_DATA_TYPES))})."
        )
    numpy_type, cell_bytes, is_integer, is_signed = ENVI_DATA_TYPES[data_type]

    interleave = (items.get("interleave") or "bsq").strip().lower()
    if interleave not in ("bsq", "bil", "bip"):
        gs.fatal(f"Unknown ENVI interleave '{interleave}'; expected BSQ, BIL or BIP.")

    byte_order = _get_int(items, "byte order", 0)
    header_offset = _get_int(items, "header offset", 0)

    wavelengths = _get_float_list(items, "wavelength")
    if wavelengths:
        scale = _wavelength_scale(items, wavelengths)
        if scale > 1.0:
            wavelengths = [value * scale for value in wavelengths]
        if len(wavelengths) != bands:
            gs.fatal(
                f"ENVI header lists {len(wavelengths)} wavelengths for {bands} bands."
            )

    fwhm = _get_float_list(items, "fwhm")
    if fwhm:
        scale = _wavelength_scale(items, fwhm)
        if scale > 1.0:
            fwhm = [value * scale for value in fwhm]
        if len(fwhm) != bands:
            gs.warning(
                f"ENVI header lists {len(fwhm)} FWHM values for {bands} bands; "
                "FWHM is ignored."
            )
            fwhm = None

    bbl = _get_float_list(items, "bbl")
    if bbl and len(bbl) != bands:
        gs.warning(
            f"ENVI header bad band list has {len(bbl)} entries for {bands} "
            "bands; it is ignored."
        )
        bbl = None

    map_info = _parse_map_info(items)
    if map_info:
        west = map_info["ref_east"] - (map_info["ref_x"] - 1.0) * map_info["ewres"]
        north = map_info["ref_north"] + (map_info["ref_y"] - 1.0) * map_info["nsres"]
        east = west + samples * map_info["ewres"]
        south = north - lines * map_info["nsres"]
    else:
        west, south, east, north = 0.0, 0.0, float(samples), float(lines)

    expected_bytes = int(samples) * int(lines) * int(bands) * cell_bytes
    try:
        file_bytes = os.path.getsize(bin_path)
    except OSError as error:
        gs.fatal(f"Cannot read ENVI binary file '{bin_path}': {error}")
    if file_bytes < header_offset + expected_bytes:
        gs.fatal(
            f"ENVI binary file '{bin_path}' is too short: "
            f"{file_bytes} bytes, but the header describes "
            f"{header_offset + expected_bytes} bytes "
            f"({samples} samples x {lines} lines x {bands} bands x "
            f"{cell_bytes} bytes + {header_offset} offset)."
        )

    return {
        "hdr_path": hdr_path,
        "bin_path": bin_path,
        "items": items,
        "samples": int(samples),
        "lines": int(lines),
        "bands": int(bands),
        "data_type": int(data_type),
        "numpy_type": numpy_type,
        "cell_bytes": cell_bytes,
        "is_integer": is_integer,
        "is_signed": is_signed,
        "interleave": interleave,
        "byte_order": int(byte_order),
        "header_offset": int(header_offset),
        "file_bytes": int(file_bytes),
        "expected_bytes": expected_bytes,
        "wavelengths": wavelengths,
        "fwhm": fwhm,
        "bbl": bbl,
        "band_names": _get_str_list(items, "band names"),
        "map_info": map_info,
        "west": west,
        "south": south,
        "east": east,
        "north": north,
        "ewres": map_info["ewres"] if map_info else 1.0,
        "nsres": map_info["nsres"] if map_info else 1.0,
        "srid": _srid_from_header(items, map_info),
        "wkt": items.get("coordinate system string"),
        "sensor_type": items.get("sensor type"),
        "description": items.get("description"),
        "acquisition_time": items.get("acquisition time"),
        "reflectance_scale_factor": _get_float(items, "reflectance scale factor"),
        "data_ignore_value": _get_float(items, "data ignore value"),
        "background": _get_float(items, "background"),
    }


# -------------------------- projection info for -p flag --------------------------


def get_envi_proj_info(path):
    """Return CRS/spatial info dict for a generic ENVI dataset."""
    hdr = read_envi_header(path)
    if not hdr["map_info"]:
        return {
            "layout": "local sensor geometry",
            "srid": "not available",
            "crs": "XY",
            "rows": hdr["lines"],
            "cols": hdr["samples"],
            "import_behavior": (
                "The ENVI header carries no 'map info' field, so the cube is "
                "imported on a pixel grid without georeferencing."
            ),
            "project_requirements": (
                "Only an XY project (created with 'grass -c XY')."
            ),
        }

    return {
        "product_type": f"ENVI {hdr['interleave'].upper()}, data type "
        f"{hdr['data_type']}, {hdr['bands']} bands",
        "layout": "grid",
        "srid": hdr["srid"] or "not available",
        "west": hdr["west"],
        "east": hdr["east"],
        "south": hdr["south"],
        "north": hdr["north"],
        "rows": hdr["lines"],
        "cols": hdr["samples"],
        "ewres": hdr["ewres"],
        "nsres": hdr["nsres"],
        "import_behavior": (
            "The map grid declared in the ENVI header is used directly; no "
            "resampling or reprojection is performed."
        ),
        "project_requirements": (
            "Project CRS must match the CRS declared in the ENVI header."
        ),
    }


# -------------------------- pixel access --------------------------


def _numpy_dtype(hdr):
    dtype = np.dtype(hdr["numpy_type"])
    return dtype.newbyteorder(">" if hdr["byte_order"] == 1 else "<")


def _open_cube_memmap(hdr):
    """Return a read-only memmap of the cube in its native interleave."""
    samples, lines, bands = hdr["samples"], hdr["lines"], hdr["bands"]
    shapes = {
        "bsq": (bands, lines, samples),
        "bil": (lines, bands, samples),
        "bip": (lines, samples, bands),
    }
    try:
        return np.memmap(
            hdr["bin_path"],
            dtype=_numpy_dtype(hdr),
            mode="r",
            offset=hdr["header_offset"],
            shape=shapes[hdr["interleave"]],
        )
    except (OSError, ValueError) as error:
        gs.fatal(f"Cannot map ENVI binary file '{hdr['bin_path']}': {error}")


def _read_band(cube, hdr, index0, nodata_values):
    """Return band `index0` as float32 with nodata replaced by NaN."""
    if hdr["interleave"] == "bsq":
        raw = cube[index0, :, :]
    elif hdr["interleave"] == "bil":
        raw = cube[:, index0, :]
    else:
        raw = cube[:, :, index0]
    band = np.array(raw, dtype=np.float32)
    for value in nodata_values:
        band[band == np.float32(value)] = np.nan
    return band


# -------------------------- cube writers --------------------------


# r3.in.bin and the garray writer open the map with
# Rast3d_open_new_opt_tile_size(..., 32), so the library picks tile dimensions
# of about 32 KB with the algorithm mirrored below
# (Rast3d_compute_optimal_tile_dimension in lib/raster3d/tilemath.c) and a
# cache of RASTER3D_DEFAULT_CACHE_SIZE tiles, 1000 by default. The cube is
# filled one z slice at a time while a tile spans several depths, so a whole
# layer of tiles in x and y stays live. When the cache cannot hold that layer,
# every tile is compressed, evicted, re-read and decompressed once per tile
# row of the slice, which turns a large cube into hours of pure overhead.
OPTIMAL_TILE_MAX_KB = 32
TILE_CACHE_MARGIN = 1.1
# RASTER3D_MAX_CACHE_SIZE is read with sscanf("%d"), so it has to stay below
# INT_MAX; the library caps the cache at that many bytes
# (g3d_cache_max / tileSize / numLengthIntern in Rast3d_fill_header), whatever
# RASTER3D_DEFAULT_CACHE_SIZE asks for, so both have to be set together.
TILE_CACHE_MAX_BYTES = 2_000_000_000
TILE_CACHE_ENV_VAR = "RASTER3D_DEFAULT_CACHE_SIZE"
TILE_CACHE_MAX_ENV_VAR = "RASTER3D_MAX_CACHE_SIZE"


def _optimal_tile_dimension(cols, rows, depths, cell_bytes=4):
    """Return the tile dimensions the RASTER3D library picks for this map."""
    x, y, z = cols, rows, depths
    divx = divy = divz = 2
    for _ in range(10000):
        if cell_bytes * x * y * z <= OPTIMAL_TILE_MAX_KB * 1024:
            break
        if y // x <= 2 and z // x <= 2:
            x = -(-cols // divx)
            divx += 1
        if x // y <= 2 and z // y <= 2:
            y = -(-rows // divy)
            divy += 1
        if x // z <= 2 and y // z <= 2:
            z = -(-depths // divz)
            divz += 1
    return x, y, z


def _available_memory_bytes():
    """Return MemAvailable in bytes, or None when it cannot be read."""
    try:
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except (OSError, IndexError, ValueError):
        pass
    return None


def _set_tile_cache_env(hdr, cell_bytes=4):
    """Size the RASTER3D tile cache for one x-y layer of tiles."""
    if os.environ.get(TILE_CACHE_ENV_VAR) or os.environ.get(TILE_CACHE_MAX_ENV_VAR):
        return

    tile_x, tile_y, tile_z = _optimal_tile_dimension(
        hdr["samples"], hdr["lines"], hdr["bands"], cell_bytes
    )
    tile_bytes = cell_bytes * tile_x * tile_y * tile_z
    layer_tiles = -(-hdr["samples"] // tile_x) * -(-hdr["lines"] // tile_y)
    wanted = int(layer_tiles * TILE_CACHE_MARGIN) + 1

    budget = TILE_CACHE_MAX_BYTES
    available = _available_memory_bytes()
    if available:
        budget = min(budget, available // 2)
    tiles = max(1000, min(wanted, budget // tile_bytes))

    os.environ[TILE_CACHE_ENV_VAR] = str(tiles)
    os.environ[TILE_CACHE_MAX_ENV_VAR] = str(
        min(TILE_CACHE_MAX_BYTES, tiles * tile_bytes + tile_bytes)
    )
    gs.verbose(
        f"RASTER3D tile cache set to {tiles} tiles of "
        f"{tile_x}x{tile_y}x{tile_z} cells ({tiles * tile_bytes / 1024**2:.0f} MB)."
    )
    if tiles < layer_tiles:
        gs.warning(
            f"One layer of 3D tiles needs {layer_tiles} tiles "
            f"({layer_tiles * tile_bytes / 1024**3:.1f} GB) but only {tiles} fit "
            "in the cache; writing the cube will be slower because tiles are "
            "recompressed and rewritten repeatedly. Set "
            f"{TILE_CACHE_ENV_VAR} and {TILE_CACHE_MAX_ENV_VAR} by hand on a "
            "machine with more memory, or import a smaller region."
        )


def _can_stream_with_r3_in_bin(hdr):
    """True when the file layout matches what r3.in.bin reads directly."""
    return (
        hdr["interleave"] == "bsq"
        and hdr["header_offset"] == 0
        and hdr["file_bytes"] == hdr["expected_bytes"]
        and not (hdr["is_integer"] is False and hdr["cell_bytes"] < 4)
    )


def _write_cube_streamed(hdr, output_name, nodata_values):
    """Import a BSQ cube with r3.in.bin, one slice at a time, no copy."""
    flags = ""
    if hdr["is_integer"]:
        flags += "i"
        if hdr["is_signed"]:
            flags += "s"
    params = {
        "input": hdr["bin_path"],
        "output": output_name,
        "bytes": hdr["cell_bytes"],
        "order": "big" if hdr["byte_order"] == 1 else "little",
        "north": hdr["north"],
        "south": hdr["south"],
        "east": hdr["east"],
        "west": hdr["west"],
        "bottom": 0,
        "top": hdr["bands"],
        "rows": hdr["lines"],
        "cols": hdr["samples"],
        "depths": hdr["bands"],
    }
    if flags:
        params["flags"] = flags
    if nodata_values:
        params["null"] = nodata_values[0]
    Module("r3.in.bin", overwrite=gs.overwrite(), **params)

    if len(nodata_values) > 1:
        gs.message(
            "Setting the remaining nodata values to NULL "
            "(one extra pass over the cube)..."
        )
        Module(
            "r3.null",
            map=output_name,
            setnull=",".join(str(value) for value in nodata_values[1:]),
            quiet=True,
        )


def _write_cube_by_band(hdr, output_name, nodata_values):
    """Import any interleave by reading band by band into a 3D array."""
    cube_array = garray.array3d(dtype=np.float32)
    bands = hdr["bands"]
    cube = _open_cube_memmap(hdr)
    gs.message(f"Loading {bands} bands from {hdr['interleave'].upper()} cube...")
    for index0 in range(bands):
        cube_array[index0, :, :] = _read_band(cube, hdr, index0, nodata_values)
        gs.percent(index0 + 1, bands, 1)
    cube_array.write(mapname=output_name, null="nan", overwrite=True)


# -------------------------- metadata --------------------------


def _populate_envi_extended_metadata(meta, hdr, validity):
    items = hdr["items"]
    meta.set_extended_value("acquisition.start_time_utc", hdr["acquisition_time"])

    meta.set_extended_value("radiometry.wavelengths_nm", hdr["wavelengths"])
    meta.set_extended_value("radiometry.fwhm_nm", hdr["fwhm"])
    mask = [1 if bool(value) else 0 for value in validity]
    meta.set_extended_value("radiometry.valid_band_mask", mask)
    meta.set_extended_value("radiometry.valid_band_count", int(sum(mask)))
    meta.set_extended_value("radiometry.scale_factor", hdr["reflectance_scale_factor"])

    meta.set_extended_value(
        "quality.nodata_values",
        [
            value
            for value in (hdr["data_ignore_value"], hdr["background"])
            if value is not None
        ],
    )

    meta.set_extended_value("processing.description", hdr["description"])

    meta.set_extended_value("envi.header_file", hdr["hdr_path"])
    meta.set_extended_value("envi.binary_file", hdr["bin_path"])
    meta.set_extended_value("envi.interleave", hdr["interleave"].upper())
    meta.set_extended_value("envi.data_type", hdr["data_type"])
    meta.set_extended_value("envi.byte_order", hdr["byte_order"])
    meta.set_extended_value("envi.header_offset", hdr["header_offset"])
    meta.set_extended_value("envi.samples", hdr["samples"])
    meta.set_extended_value("envi.lines", hdr["lines"])
    meta.set_extended_value("envi.bands", hdr["bands"])
    meta.set_extended_value("envi.sensor_type", hdr["sensor_type"])
    meta.set_extended_value("envi.band_names", hdr["band_names"])
    meta.set_extended_value("envi.data_ignore_value", hdr["data_ignore_value"])
    meta.set_extended_value("envi.background", hdr["background"])
    meta.set_extended_value(
        "envi.reflectance_scale_factor", hdr["reflectance_scale_factor"]
    )
    meta.set_extended_value("envi.coordinate_system_string", hdr["wkt"])
    meta.set_extended_value("envi.map_info", items.get("map info"))
    meta.set_extended_value(
        "envi.geotransform",
        [hdr["west"], hdr["ewres"], 0, hdr["north"], 0, -hdr["nsres"]],
    )


def _write_metadata(
    hdr,
    output_name,
    validity,
    composites,
    custom_wavelengths,
    strength_val,
    nodata_values,
):
    quantity = None
    units = None
    if hdr["reflectance_scale_factor"]:
        quantity = "surface_reflectance"
        units = f"unitless (reflectance), stored values scaled by {hdr['reflectance_scale_factor']:g}"

    meta = HyperMetadata.for_spectral_data(
        wavelengths=hdr["wavelengths_nm"],
        fwhm=hdr["fwhm"],
        sensor=hdr["sensor_type"] or "ENVI",
        radiometric_quantity=quantity,
        radiometric_units=units,
        acquisition_datetime=hdr["acquisition_time"],
    )
    meta.set_validity(validity)
    _populate_envi_extended_metadata(meta, hdr, validity)

    mapset = gs.gisenv().get("MAPSET", "")
    out_full = (
        f"{output_name}@{mapset}" if mapset and "@" not in output_name else output_name
    )
    cmd = [
        "i.hyper.import",
        f"input={hdr['hdr_path']}",
        "product=envi",
        f"output={output_name}",
        f"strength={strength_val}",
    ]
    if composites:
        cmd.append(f"composites={','.join(composites)}")
    if custom_wavelengths:
        cmd.append("composites_custom=" + ",".join(str(v) for v in custom_wavelengths))
    if nodata_values:
        cmd.append("nodata=" + ",".join(str(v) for v in nodata_values))
    meta.add_history_entry(
        command=" ".join(cmd),
        inputs=[],
        outputs=[{"id": meta.dataset_id, "map_name": out_full}],
    )
    meta.save(output_name, save_region=True)


# -------------------------- import --------------------------


def _parse_nodata_option(raw, hdr):
    """Resolve the nodata values to set to NULL."""
    if raw is None or str(raw).strip() == "":
        header_value = hdr["data_ignore_value"]
        if header_value is None:
            return []
        if hdr["background"] is not None and hdr["background"] != header_value:
            gs.message(
                "ENVI header also declares "
                f"background={hdr['background']:g}; add it with "
                f"nodata={header_value:g},{hdr['background']:g} to set it to "
                "NULL as well."
            )
        return [header_value]

    text = str(raw).strip()
    if text.lower() == "none":
        return []
    values = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            values.append(float(part))
        except ValueError:
            gs.fatal(f"Invalid nodata value '{part}'. Example: nodata=15000,-1")
    return values


def _resolve_composites(composites, custom_wavelengths):
    wanted = []
    if composites:
        lut = {key.upper(): (key, value) for key, value in COMPOSITES.items()}
        for comp in composites:
            key = comp.strip().upper()
            if key in lut:
                wanted.append(lut[key])
            else:
                gs.warning(f"Ignored unknown composite '{comp}'.")
    if custom_wavelengths:
        if len(custom_wavelengths) != 3:
            gs.fatal(
                "Custom composites must provide exactly 3 wavelengths, "
                "e.g. 850,1650,660"
            )
        wanted.append(("CUSTOM", [float(x) for x in custom_wavelengths]))
    return wanted


def _make_composites(hdr, output_name, wanted, strength_val, nodata_values):
    if not wanted:
        return
    if not hdr["wavelengths"]:
        gs.warning(
            "The ENVI header carries no wavelengths; composites cannot be generated."
        )
        return

    valid_band_indices = [
        index0 for index0, value in enumerate(hdr["wavelengths_validity"]) if value
    ]
    if not valid_band_indices:
        gs.warning("No valid bands available for composites.")
        return
    valid_wavelengths = [hdr["wavelengths"][index0] for index0 in valid_band_indices]

    cube = _open_cube_memmap(hdr)
    temp_bands = {}
    created_names = []

    def ensure_band_written(index0):
        if index0 in temp_bands:
            return temp_bands[index0]
        name = _temp_name(f"{output_name}_b{index0 + 1:03d}")
        _write_float_raster(name, _read_band(cube, hdr, index0, nodata_values))
        temp_bands[index0] = name
        created_names.append(name)
        return name

    wl_min = min(valid_wavelengths)
    wl_max = max(valid_wavelengths)
    for name, targets in wanted:
        chosen = [
            valid_band_indices[_find_nearest_band_1based(wl, valid_wavelengths)]
            for wl in targets
        ]
        outside = [wl for wl in targets if wl < wl_min or wl > wl_max]
        if outside:
            gs.warning(
                f"Composite '{name.lower()}' asks for "
                f"{', '.join(f'{wl:g} nm' for wl in outside)}, outside the "
                f"cube range {wl_min:g}-{wl_max:g} nm."
            )
        if len(set(chosen)) < 3:
            gs.warning(
                f"Composite '{name.lower()}' skipped: its three wavelengths "
                "resolve to fewer than three distinct bands in this cube."
            )
            continue
        maps = [ensure_band_written(index0) for index0 in chosen]
        enhance_flags = "p" if name.upper() == "RGB" else ""
        Module(
            "i.colors.enhance",
            red=maps[0],
            green=maps[1],
            blue=maps[2],
            strength=str(strength_val),
            flags=enhance_flags,
            quiet=True,
        )
        outname = f"{output_name}_{name.lower().replace('-', '_')}"
        Module(
            "r.composite",
            red=maps[0],
            green=maps[1],
            blue=maps[2],
            output=outname,
            quiet=True,
            overwrite=True,
        )
        gs.info(f"Generated composite raster: {outname}")

    if created_names:
        Module(
            "g.remove",
            type="raster",
            name=",".join(created_names),
            flags="f",
            quiet=True,
        )


def import_envi(
    input_path,
    output_name,
    composites=None,
    custom_wavelengths=None,
    strength_val=96,
    nodata=None,
):
    """Import a generic ENVI cube described by its .hdr into a 3D raster."""
    hdr = read_envi_header(input_path)
    nodata_values = _parse_nodata_option(nodata, hdr)
    wanted = _resolve_composites(composites, custom_wavelengths)

    bands = hdr["bands"]
    if hdr["wavelengths"]:
        hdr["wavelengths_nm"] = hdr["wavelengths"]
    else:
        gs.warning(
            "The ENVI header carries no 'wavelength' field; the band axis is "
            "written without wavelengths and spectral i.hyper.* modules will "
            "not work on this cube."
        )
        hdr["wavelengths_nm"] = [float("nan")] * bands

    # A bad band list, when present, is the only band validity the header gives.
    if hdr["bbl"]:
        validity = [bool(value) for value in hdr["bbl"]]
        if not any(validity):
            gs.fatal("The ENVI bad band list marks every band as invalid.")
    else:
        validity = [True] * bands
    hdr["wavelengths_validity"] = validity

    gs.info(
        f"ENVI {hdr['interleave'].upper()} cube: {hdr['samples']} samples x "
        f"{hdr['lines']} lines x {bands} bands, data type {hdr['data_type']}"
    )
    if hdr["reflectance_scale_factor"]:
        gs.message(
            "Values are imported as stored; the header reflectance scale "
            f"factor ({hdr['reflectance_scale_factor']:g}) is recorded in the "
            "metadata. Divide by it with r3.mapcalc for physical reflectance."
        )

    gs.use_temp_region()
    try:
        Module(
            "g.region",
            w=hdr["west"],
            e=hdr["east"],
            s=hdr["south"],
            n=hdr["north"],
            rows=hdr["lines"],
            cols=hdr["samples"],
            quiet=True,
        )
        Module(
            "g.region",
            nsres3=hdr["nsres"],
            ewres3=hdr["ewres"],
            b=0,
            t=bands,
            tbres=1,
            quiet=True,
        )

        _set_tile_cache_env(hdr)
        if _can_stream_with_r3_in_bin(hdr):
            _write_cube_streamed(hdr, output_name, nodata_values)
        else:
            _write_cube_by_band(hdr, output_name, nodata_values)
        gs.info(f"Created 3D raster with all bands: {output_name} ({bands} slices).")

        try:
            _write_metadata(
                hdr,
                output_name,
                validity,
                composites,
                custom_wavelengths,
                strength_val,
                nodata_values,
            )
        except Exception as error:
            gs.warning(f"Failed to write r3 metadata: {error}")

        _make_composites(hdr, output_name, wanted, strength_val, nodata_values)
    finally:
        gs.del_temp_region()


# -------------------------- entry --------------------------


def run_import(options, flags):
    custom = None
    if options.get("composites_custom"):
        try:
            custom = [float(x.strip()) for x in options["composites_custom"].split(",")]
            if len(custom) != 3:
                raise ValueError
        except Exception:
            gs.fatal("Invalid format for composites_custom. Example: 850,1650,660")

    strength_opt = options.get("strength")
    if strength_opt is None or str(strength_opt).strip() == "":
        strength_val = 96
    else:
        try:
            strength_val = int(str(strength_opt).strip())
        except Exception:
            gs.fatal("Invalid strength. Provide an integer 0-100.")
        if not (0 <= strength_val <= 100):
            gs.fatal("Invalid strength. Provide an integer 0-100.")

    comps = (
        [c.strip() for c in options["composites"].split(",")]
        if options.get("composites")
        else None
    )
    import_envi(
        input_path=options["input"],
        output_name=options["output"],
        composites=comps,
        custom_wavelengths=custom,
        strength_val=strength_val,
        nodata=options.get("nodata"),
    )
