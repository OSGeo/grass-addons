"""Integration tests for r.geodetector using synthetic GRASS rasters."""

import csv
import inspect
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys

import grass.script as gs
import pytest

MODULE_PATH = pathlib.Path(__file__).resolve().parents[1] / "r.geodetector.py"


def module_command():
    """Return the installed command or fall back to the local source script."""
    installed = shutil.which("r.geodetector")
    if installed:
        return [installed]
    return [sys.executable, str(MODULE_PATH)]


def session_env(session):
    """Return the session environment, compatible with GRASS 8.4 and newer."""
    return getattr(session, "env", os.environ.copy())


def init_session(project):
    """Start a session without leaking environment changes when supported."""
    if "env" in inspect.signature(gs.setup.init).parameters:
        return gs.setup.init(project, env=os.environ.copy())
    return gs.setup.init(project)


def run_module(session, *args, expect_success=True):
    """Run r.geodetector in an active GRASS session."""
    proc = subprocess.run(
        [*module_command(), *args],
        env=session_env(session),
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    if expect_success:
        assert proc.returncode == 0, proc.stdout + proc.stderr
    else:
        assert proc.returncode != 0, proc.stdout + proc.stderr
    return proc


@pytest.fixture
def xy_session(tmp_path):
    """Active GRASS session with deterministic 10x10 synthetic rasters."""
    project = tmp_path / "gdet_xy"
    gs.create_project(project)
    env = None
    with init_session(project) as session:
        env = session_env(session)
        gs.run_command("g.region", n=10, s=0, e=10, w=0, res=1, env=env)
        gs.mapcalc("Y = row() + col()", env=env)
        gs.mapcalc("X1 = if(row() <= 5, 1, 2)", env=env)
        gs.mapcalc("X2 = if(col() <= 5, 10, 20)", env=env)
        gs.mapcalc("X3 = row()", env=env)
        gs.mapcalc("CONST = 7", env=env)
        yield session


def test_interface_description(xy_session):
    """The parser exposes all documented options and flags."""
    proc = run_module(xy_session, "--interface-description")
    assert '<parameter name="response"' in proc.stdout
    assert '<parameter name="factors"' in proc.stdout
    assert '<parameter name="method"' in proc.stdout
    assert '<flag name="s"' in proc.stdout


def test_factor_detector_analytic_values(xy_session):
    """Factor q, F, and p match analytically derived values."""
    proc = run_module(
        xy_session,
        "response=Y",
        "factors=X1",
        "method=categorical",
        "detectors=factor",
        "format=json",
        "-s",
    )
    payload = json.loads(proc.stdout)
    assert len(payload["factor"]) == 1
    item = payload["factor"][0]
    assert item["factor"] == "X1"
    assert item["n"] == 100
    assert item["layers"] == 2
    assert item["q"] == pytest.approx(25.0 / 66.0, abs=1e-12)
    assert item["f_stat"] == pytest.approx(59.75609756, rel=1e-9)
    assert item["p_value"] < 1e-10


def test_interaction_independent_and_enhance(xy_session):
    """Independent additive factors and perfectly redundant factors classify correctly."""
    proc = run_module(
        xy_session,
        "response=Y",
        "factors=X1,X2,X3",
        "method=categorical",
        "detectors=interaction",
        "format=json",
        "-s",
    )
    items = {
        (item["factor_1"], item["factor_2"]): item
        for item in json.loads(proc.stdout)["interaction"]
    }
    assert items[("X1", "X2")]["interaction"] == "independent"
    nested = items[("X1", "X3")]
    assert nested["q12"] == pytest.approx(0.5)
    assert nested["q12"] == pytest.approx(nested["q2"])
    assert nested["interaction"] == "bi_factor_enhance"
    assert nested["boundary"] is True


def test_risk_and_ecological_detectors(xy_session):
    """Risk t-tests and ecological F-tests match analytic expectations."""
    proc = run_module(
        xy_session,
        "response=Y",
        "factors=X1,X2",
        "method=categorical",
        "detectors=risk,ecological",
        "format=json",
        "-s",
    )
    payload = json.loads(proc.stdout)
    risk = payload["risk"]
    assert len(risk) == 2
    assert risk[0]["mean_a"] == pytest.approx(8.5)
    assert risk[0]["mean_b"] == pytest.approx(13.5)
    assert risk[0]["significant"] is True
    assert risk[0]["p_adjust"] >= risk[0]["p_value"]
    eco = payload["ecological"][0]
    assert eco["f_stat"] == pytest.approx(1.0)
    assert eco["p_value"] == pytest.approx(1.0)
    assert eco["different"] is False


def test_csv_report_is_tidy(xy_session):
    """CSV output parses as a single tidy table covering all detectors."""
    proc = run_module(
        xy_session,
        "response=Y",
        "factors=X1,X2",
        "method=categorical",
        "format=csv",
        "-s",
    )
    rows = list(csv.DictReader(io.StringIO(proc.stdout)))
    detectors = {row["detector"] for row in rows}
    assert detectors == {"factor", "interaction", "risk", "ecological"}
    factor_rows = [row for row in rows if row["detector"] == "factor"]
    assert factor_rows[0]["statistic"] == "q"
    assert "method=categorical" in factor_rows[0]["details"]


def test_auto_discretization_selects_categorical(xy_session):
    """Automatic selection keeps integer land-use-like categories intact."""
    proc = run_module(
        xy_session,
        "response=Y",
        "factors=X1,X3",
        "method=auto",
        "classes=4",
        "detectors=factor",
        "format=json",
        "-s",
    )
    items = {item["factor"]: item for item in json.loads(proc.stdout)["factor"]}
    assert items["X1"]["method"] == "auto:categorical"
    assert items["X1"]["q"] == pytest.approx(25.0 / 66.0, abs=1e-12)
    assert items["X3"]["method"].startswith("auto:")


def test_custom_breaks_and_continuous_methods(xy_session):
    """Explicit breaks and named discretization methods produce expected strata."""
    proc = run_module(
        xy_session,
        "response=Y",
        "factors=X3",
        "method=custom",
        "breaks=3;7",
        "detectors=factor",
        "format=json",
        "-s",
    )
    item = json.loads(proc.stdout)["factor"][0]
    assert item["method"] == "custom"
    assert item["layers"] == 3
    assert item["breaks"] == [3.0, 7.0]
    assert 0.4 < item["q"] < 0.6

    for method in ("quantile", "equal", "natural", "stddev"):
        proc = run_module(
            xy_session,
            "response=Y",
            "factors=X3",
            f"method={method}",
            "classes=4",
            "detectors=factor",
            "format=json",
            "-s",
        )
        result = json.loads(proc.stdout)["factor"][0]
        assert result["method"] == method
        assert 2 <= result["layers"] <= 4
        assert 0.0 <= result["q"] <= 1.0


def test_noncentral_f_test(xy_session):
    """Non-central F-test returns a valid probability with N*q as lambda."""
    proc = run_module(
        xy_session,
        "response=Y",
        "factors=X1",
        "method=categorical",
        "test=noncentral",
        "detectors=factor",
        "format=json",
        "-s",
    )
    item = json.loads(proc.stdout)["factor"][0]
    assert item["ncp"] == pytest.approx(item["n"] * item["q"])
    assert 0.0 < item["p_value"] < 1.0


def test_risk_raster_output(xy_session):
    """Optional risk raster contains stratum means and preserves NULLs."""
    proc = run_module(
        xy_session,
        "response=Y",
        "factors=X1",
        "method=categorical",
        "detectors=factor",
        "format=csv",
        "risk_raster=GDET_RISK",
        "-s",
    )
    assert "Risk raster <GDET_RISK>" in proc.stderr
    stats = gs.parse_command(
        "r.univar", map="GDET_RISK", flags="g", env=session_env(xy_session)
    )
    assert float(stats["min"]) == pytest.approx(8.5)
    assert float(stats["max"]) == pytest.approx(13.5)
    assert float(stats["mean"]) == pytest.approx(11.0)

    gs.mapcalc(
        "Y_NULL = if(row() == 1 && col() == 1, null(), Y)", env=session_env(xy_session)
    )
    run_module(
        xy_session,
        "response=Y_NULL",
        "factors=X1",
        "method=categorical",
        "detectors=factor",
        "format=csv",
        "risk_raster=GDET_RISK_NULL",
        "-s",
    )
    null_stats = gs.parse_command(
        "r.univar", map="GDET_RISK_NULL", flags="g", env=session_env(xy_session)
    )
    assert null_stats["null_cells"] == "1"


def test_mask_is_respected(xy_session):
    """An active raster mask restricts the analyzed cells."""
    gs.mapcalc("MASK = if(row() <= 5, 1, null())", env=session_env(xy_session))
    try:
        proc = run_module(
            xy_session,
            "response=Y",
            "factors=X1",
            "method=categorical",
            "detectors=factor",
            "format=json",
            "-s",
        )
        item = json.loads(proc.stdout)["factor"][0]
        assert item["n"] == 50
        assert item["layers"] == 1
        assert item["q"] == pytest.approx(0.0)
    finally:
        gs.run_command(
            "g.remove",
            flags="f",
            type="raster",
            name="MASK",
            env=session_env(xy_session),
        )


def test_output_file_and_overwrite_protection(xy_session, tmp_path):
    """Output file writing and overwrite protection behave as in core modules."""
    report = tmp_path / "report.md"
    run_module(
        xy_session,
        "response=Y",
        "factors=X1",
        "method=categorical",
        "format=markdown",
        f"output={report}",
        "-s",
    )
    assert "## Factor detector" in report.read_text(encoding="utf-8")
    run_module(
        xy_session,
        "response=Y",
        "factors=X1",
        "method=categorical",
        f"output={report}",
        expect_success=False,
    )
    run_module(
        xy_session,
        "response=Y",
        "factors=X1",
        "method=categorical",
        f"output={report}",
        "--o",
        "-s",
    )


def test_invalid_inputs_fail_cleanly(xy_session):
    """Zero-variance responses and missing maps produce clear errors."""
    run_module(
        xy_session,
        "response=CONST",
        "factors=X1",
        "method=categorical",
        expect_success=False,
    )
    run_module(
        xy_session,
        "response=Y",
        "factors=NO_SUCH_MAP",
        expect_success=False,
    )
