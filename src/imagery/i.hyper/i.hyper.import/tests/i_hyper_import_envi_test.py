"""Tests of i.hyper.import product=envi on small synthetic ENVI cubes."""

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

import grass.script as gs


EPSG = 32631
WEST, NORTH, RES = 500000.0, 4800030.0, 10.0
SAMPLES, LINES, BANDS = 4, 3, 5
WAVELENGTHS_UM = [0.45, 0.55, 0.65, 0.85, 1.60]


def cube_values():
    """Distinct value per cell: band * 100 + line * 10 + sample (bands, lines, samples)."""
    b, r, c = np.meshgrid(
        np.arange(BANDS), np.arange(LINES), np.arange(SAMPLES), indexing="ij"
    )
    return (b * 100 + r * 10 + c).astype(np.float32)


def write_envi(
    folder,
    name,
    data,
    interleave="bsq",
    data_type=4,
    dtype="<f4",
    byte_order=0,
    offset=0,
    extra="",
):
    """Write an ENVI cube and header; data is (bands, lines, samples)."""
    if interleave == "bsq":
        arr = data
    elif interleave == "bil":
        arr = data.transpose(1, 0, 2)
    else:
        arr = data.transpose(1, 2, 0)
    binary = folder / f"{name}.{interleave}"
    with open(binary, "wb") as out:
        out.write(b"\0" * offset)
        out.write(np.ascontiguousarray(arr).astype(dtype).tobytes())
    lines = [
        "ENVI",
        f"samples = {SAMPLES}",
        f"lines = {LINES}",
        f"bands = {BANDS}",
        f"header offset = {offset}",
        "file type = ENVI Standard",
        f"data type = {data_type}",
        f"interleave = {interleave}",
        f"byte order = {byte_order}",
        f"map info = {{UTM, 1, 1, {WEST}, {NORTH}, {RES}, {RES}, 31, North, WGS-84, units=Meters}}",
        "wavelength units = Micrometers",
        "wavelength = {" + ", ".join(str(w) for w in WAVELENGTHS_UM) + "}",
        "fwhm = {0.01, 0.01, 0.01, 0.01, 0.01}",
    ]
    if extra:
        lines.append(extra)
    header = folder / f"{name}.hdr"
    header.write_text("\n".join(lines) + "\n")
    return header


def read_cube(envi, name):
    """3D raster values as (depths, rows, cols), NaN for NULL."""
    envi.tools.g_region(raster_3d=name)
    path = envi.folder / f"{name}.txt"
    envi.tools.r3_out_ascii(
        input=name, output=str(path), flags="h", null_value="nan", precision=6
    )
    vals = np.array([float(v) for v in path.read_text().split()], dtype=float)
    return vals.reshape(BANDS, LINES, SAMPLES)


def hyper_json(env, name):
    genv = gs.gisenv(env=env)
    path = Path(
        genv["GISDBASE"],
        genv["LOCATION_NAME"],
        genv["MAPSET"],
        "grid3",
        name,
        "hyper.json",
    )
    return json.loads(path.read_text())


def test_bsq_float_streamed(envi):
    data = cube_values()
    hdr = write_envi(envi.folder, "cube", data, extra="bbl = {1, 1, 0, 1, 1}")
    envi.tools.i_hyper_import(input=str(hdr), product="envi", output="cube")

    info = gs.parse_command("r3.info", map="cube", flags="g", env=envi.env)
    assert (int(info["cols"]), int(info["rows"]), int(info["depths"])) == (
        SAMPLES,
        LINES,
        BANDS,
    )
    assert float(info["west"]) == pytest.approx(WEST)
    assert float(info["north"]) == pytest.approx(NORTH)
    assert float(info["ewres"]) == pytest.approx(RES)

    # r3.out.ascii writes rows from north to south, as the ENVI lines.
    assert np.allclose(read_cube(envi, "cube"), data)

    meta = hyper_json(envi.env, "cube")
    assert meta["bands"]["wavelength"] == pytest.approx(
        [w * 1000.0 for w in WAVELENGTHS_UM]
    )
    assert meta["bands"]["fwhm"] == pytest.approx([10.0] * BANDS)
    assert meta["bands"]["validity"] == [1, 1, 0, 1, 1]


def test_bil_int16_big_endian_offset_and_nodata(envi):
    data = cube_values().astype(np.int16)
    data[0, 0, 0] = -9999
    hdr = write_envi(
        envi.folder,
        "bil",
        data,
        interleave="bil",
        data_type=2,
        dtype=">i2",
        byte_order=1,
        offset=64,
        extra="data ignore value = -9999",
    )
    envi.tools.i_hyper_import(input=str(hdr), product="envi", output="bil")

    vals = read_cube(envi, "bil")
    assert np.isnan(vals[0, 0, 0])
    expected = data.astype(float)
    expected[0, 0, 0] = np.nan
    assert np.allclose(vals, expected, equal_nan=True)


def test_extra_nodata_values_and_none(envi):
    data = cube_values()
    data[1, 2, 3] = -1.0
    hdr = write_envi(envi.folder, "nd", data, extra="data ignore value = 0")

    envi.tools.i_hyper_import(
        input=str(hdr), product="envi", output="nd", nodata="0,-1"
    )
    vals = read_cube(envi, "nd")
    assert np.isnan(vals[0, 0, 0])
    assert np.isnan(vals[1, 2, 3])
    assert np.isfinite(vals).sum() == BANDS * LINES * SAMPLES - 2

    envi.tools.i_hyper_import(
        input=str(hdr), product="envi", output="nd_all", nodata="none"
    )
    assert np.isfinite(read_cube(envi, "nd_all")).all()


def test_print_projection_info(envi):
    hdr = write_envi(envi.folder, "p", cube_values())
    proc = gs.start_command(
        "i.hyper.import",
        input=str(hdr),
        product="envi",
        flags="p",
        stderr=subprocess.PIPE,
        env=envi.env,
    )
    _out, err = proc.communicate()
    text = err.decode() if isinstance(err, bytes) else err
    assert proc.returncode == 0
    assert "EPSG:32631" in text
    assert f"cols: {SAMPLES}" in text
    assert f"rows: {LINES}" in text
