#!/usr/bin/env python3
"""Synthetic-data tests for r.slope.uncertainty.

The ``session`` fixture boots a temporary projected GRASS project, so the
tests can be run directly with pytest without a pre-existing GRASS session:

    pytest --verbose tests
"""

import base64
import json
import os
import subprocess
import sys
from datetime import datetime

import numpy as np

import grass.script as gs


SCRIPT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "r.slope.uncertainty.py")
)

# pygrass uses the C libraries through ctypes. Reading rasters in a child
# process with the session environment also works on Windows, where the
# C libraries of the parent pytest process do not pick up changes to
# os.environ made by gs.setup.init().
_READ_RASTER_CODE = """
import base64
import sys
import numpy as np
from grass.pygrass.raster import RasterRow

with RasterRow(sys.argv[1], mode="r") as rast:
    rows, cols = rast.info.rows, rast.info.cols
    out = np.empty((rows, cols), dtype=np.float64)
    for row in range(rows):
        out[row] = np.asarray(rast[row], dtype=np.float64)
sys.stdout.write(f"{rows} {cols}\\n")
sys.stdout.flush()
sys.stdout.buffer.write(base64.b64encode(out.tobytes()))
"""


def read_raster(name, env, cwd):
    """Read a raster map into float64 numpy array; GRASS NULL becomes NaN."""
    proc = subprocess.run(
        [sys.executable, "-c", _READ_RASTER_CODE, name],
        capture_output=True,
        check=True,
        cwd=cwd,
        env=env,
    )
    shape_line, encoded = proc.stdout.split(b"\n", 1)
    rows, cols = (int(value) for value in shape_line.split())
    return np.frombuffer(base64.b64decode(encoded), dtype=np.float64).reshape(
        rows, cols
    )


def run_module(prefix, env, cwd, **kwargs):
    """Run the plugin as a subprocess and return (returncode, stdout, stderr)."""
    args = [sys.executable, SCRIPT, "prefix={}".format(prefix)]
    for key, value in kwargs.items():
        args.append("{}={}".format(key.replace("_", ""), value))
    # GRASS messages on Windows may be in the system code page (GBK),
    # so decode defensively instead of assuming UTF-8.
    proc = subprocess.run(args, capture_output=True, cwd=cwd, env=env)
    stdout = proc.stdout.decode("utf-8", errors="replace")
    stderr = proc.stderr.decode("utf-8", errors="replace")
    return proc.returncode, stdout, stderr


def report_for(prefix, cwd):
    with open(
        os.path.join(cwd, "{}_report.json".format(prefix)), encoding="utf-8"
    ) as fh:
        return json.load(fh)


def run_ok(prefix, env, cwd, **kwargs):
    """Run the module expecting success and return its JSON report."""
    rc, out, err = run_module(prefix, env, cwd, **kwargs)
    assert rc == 0, "Module failed:\nSTDOUT:\n{}\nSTDERR:\n{}".format(out, err)
    return report_for(prefix, cwd)


def test_zero_sigma_converges_to_deterministic_slope(session, tmp_path):
    """T1: sigma_z=0 reproduces deterministic slope and gives zero std."""
    env, cwd = session.env, tmp_path
    run_ok(
        "slu_t_zero",
        env,
        cwd,
        elevation="slu_plane",
        sigma_z=0.0,
        iterations=3,
        seed=1,
    )
    mean = read_raster("slu_t_zero_mean", env, cwd)
    std = read_raster("slu_t_zero_std", env, cwd)
    det = read_raster("slu_det", env, cwd)
    analytic_slope = float(np.degrees(np.arctan(np.hypot(0.1, 0.05))))
    assert np.allclose(mean, det, equal_nan=True, atol=1e-6)
    assert np.isclose(float(np.nanmean(mean)), analytic_slope, atol=1e-4)
    assert float(np.nanmax(std)) == 0.0


def test_small_sigma_converges(session, tmp_path):
    """T2: tiny sigma_z yields near-deterministic slope."""
    env, cwd = session.env, tmp_path
    run_ok(
        "slu_t_small",
        env,
        cwd,
        elevation="slu_plane",
        sigma_z=1e-6,
        iterations=5,
        seed=2,
    )
    mean = read_raster("slu_t_small_mean", env, cwd)
    std = read_raster("slu_t_small_std", env, cwd)
    det = read_raster("slu_det", env, cwd)
    assert float(np.nanmax(np.abs(mean - det))) < 1e-3
    assert float(np.nanmax(std)) < 1e-3


def test_same_seed_is_bit_exact(session, tmp_path):
    """T3: identical seed gives bit-exact reproducible output."""
    env, cwd = session.env, tmp_path
    r1 = run_ok(
        "slu_t_seed_a",
        env,
        cwd,
        elevation="slu_plane",
        sigma_z=0.5,
        iterations=8,
        seed=42,
    )
    r2 = run_ok(
        "slu_t_seed_b",
        env,
        cwd,
        elevation="slu_plane",
        sigma_z=0.5,
        iterations=8,
        seed=42,
    )
    for suffix in ("_mean", "_std"):
        a = read_raster("slu_t_seed_a" + suffix, env, cwd)
        b = read_raster("slu_t_seed_b" + suffix, env, cwd)
        assert np.array_equal(a, b, equal_nan=True), suffix
    assert r1["inputs"]["seed"] == 42
    assert r2["inputs"]["seed"] == 42
    assert float(np.nanmean(read_raster("slu_t_seed_a_std", env, cwd))) > 0.0


def test_flat_plane_with_noise(session, tmp_path):
    """T4: zero slope plus noise produces positive slope and uncertainty."""
    env, cwd = session.env, tmp_path
    run_ok(
        "slu_t_flat",
        env,
        cwd,
        elevation="slu_flat",
        sigma_z=0.5,
        iterations=10,
        seed=7,
    )
    mean = read_raster("slu_t_flat_mean", env, cwd)
    std = read_raster("slu_t_flat_std", env, cwd)
    assert float(np.nanmean(mean)) > 0.0
    assert float(np.nanmean(std)) > 0.0
    assert np.isfinite(mean[50, 50])
    assert np.isfinite(std[50, 50])


def test_null_propagation(session, tmp_path):
    """T5: DEM NULLs propagate to outputs without failure."""
    env, cwd = session.env, tmp_path
    run_ok(
        "slu_t_null",
        env,
        cwd,
        elevation="slu_hole",
        sigma_z=0.2,
        iterations=3,
        seed=3,
    )
    mean = read_raster("slu_t_null_mean", env, cwd)
    std = read_raster("slu_t_null_std", env, cwd)
    assert np.isnan(mean[50, 50])
    assert np.isnan(std[50, 50])
    assert int(np.count_nonzero(np.isnan(mean))) > 59 * 59
    assert np.isfinite(mean[5, 5])


def test_region_restored_and_temp_maps_cleaned(session, tmp_path):
    """T6 & T7: original computational region is restored; no temp maps remain."""
    env, cwd = session.env, tmp_path
    gs.run_command("g.region", n=80, s=20, e=80, w=20, res=2, env=env)
    before = gs.parse_command("g.region", flags="g", env=env)
    try:
        run_ok(
            "slu_t_region",
            env,
            cwd,
            elevation="slu_plane",
            sigma_z=0.1,
            iterations=2,
            seed=5,
        )
        after = gs.parse_command("g.region", flags="g", env=env)
        assert before == after
        rasters = [
            line.strip()
            for line in gs.read_command(
                "g.list", type="raster", quiet=True, env=env
            ).splitlines()
        ]
        assert not [r for r in rasters if r.startswith("tmp_")], (
            "Temporary raster maps were left behind"
        )
    finally:
        gs.run_command("g.region", n=100, s=0, e=100, w=0, res=1, env=env)


def test_report_metadata(session, tmp_path):
    """T9: JSON report contains required provenance metadata."""
    env, cwd = session.env, tmp_path
    report = run_ok(
        "slu_t_report",
        env,
        cwd,
        elevation="slu_plane",
        sigma_z=0.3,
        iterations=4,
        seed=11,
    )
    assert report["module"] == "r.slope.uncertainty"
    assert report["inputs"]["sigma_z"] == 0.3
    assert report["inputs"]["iterations"] == 4
    assert report["inputs"]["seed"] == 11
    assert not report["inputs"]["seed_generated"]
    assert report["grass_version"]
    assert report["crs"]["proj"].lower() not in ("ll", "xy", "")
    assert "sensitivity" in report["assumptions"]["disclaimer"].lower()
    assert report["summary"]["valid_cells"] == 10000
    assert "not a DEM accuracy" in report["assumptions"]["disclaimer"]
    datetime.fromisoformat(report["timestamp_utc"])
    assert os.path.isfile(report["outputs"]["report"])


def test_generated_seed_is_recorded(session, tmp_path):
    """Omitting seed still produces a reproducible, recorded seed."""
    env, cwd = session.env, tmp_path
    report = run_ok(
        "slu_t_autoseed",
        env,
        cwd,
        elevation="slu_plane",
        sigma_z=0.2,
        iterations=2,
    )
    assert report["inputs"]["seed_generated"]
    assert isinstance(report["inputs"]["seed"], int)
    assert report["inputs"]["seed"] >= 0


def test_invalid_inputs_rejected(session, tmp_path):
    """T8: illegal parameters and output collisions fail without side effects."""
    env, cwd = session.env, tmp_path
    for kwargs in (
        {"elevation": "slu_plane", "sigma_z": -1.0, "iterations": 2, "seed": 1},
        {"elevation": "slu_plane", "sigma_z": 0.5, "iterations": 1, "seed": 1},
        {
            "elevation": "slu_nonexistent",
            "sigma_z": 0.5,
            "iterations": 2,
            "seed": 1,
        },
    ):
        rc, _, _ = run_module("slu_t_bad", env, cwd, **kwargs)
        assert rc != 0, "Expected failure for {}".format(kwargs)
        assert not gs.find_file("slu_t_bad_mean", element="cell", env=env)["file"]

    # Output collision without --overwrite
    run_ok(
        "slu_t_collision",
        env,
        cwd,
        elevation="slu_plane",
        sigma_z=0.0,
        iterations=2,
        seed=1,
    )
    rc, _, err = run_module(
        "slu_t_collision",
        env,
        cwd,
        elevation="slu_plane",
        sigma_z=0.0,
        iterations=2,
        seed=1,
    )
    assert rc != 0
    assert "already exists" in err
