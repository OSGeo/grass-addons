"""Numerical unit tests for the GTWR core algorithms in v.gtwr.py."""

import importlib.util
import math
from pathlib import Path

import numpy as np
import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / "v.gtwr.py"
SPEC = importlib.util.spec_from_file_location("v_gtwr", MODULE_PATH)
gtwr = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gtwr)


def synthetic_data(n_per_period=12, n_periods=6, seed=7):
    """Build a spatiotemporal panel with time-varying slopes."""
    rng = np.random.default_rng(seed)
    sites = [
        (float(rng.uniform(0, 100)), float(rng.uniform(0, 100)))
        for _ in range(n_per_period)
    ]
    coords, times, x1, x2, y = [], [], [], [], []
    for t in range(n_periods):
        for u, v in sites:
            a = float(rng.uniform(-2, 2))
            b = float(rng.uniform(-2, 2))
            eps = float(rng.normal(0, 0.02))
            beta0 = 1.0 + 0.4 * t
            beta1 = 2.0 + 0.5 * t + 0.02 * u
            beta2 = -1.0 - 0.3 * t
            coords.append((u, v))
            times.append(float(t))
            x1.append(a)
            x2.append(b)
            y.append(beta0 + beta1 * a + beta2 * b + eps)
    return (
        np.asarray(coords),
        np.asarray(times),
        np.asarray(x1),
        np.asarray(x2),
        np.asarray(y),
    )


def design(coords, times, x1, x2, y):
    Z = np.column_stack([y, np.ones(len(y)), x1, x2])
    spatial = gtwr.spatial_distance_matrix(coords)
    temporal = np.abs(times[:, None] - times[None, :])
    return Z, spatial, temporal


def test_kernel_weights():
    assert gtwr.kernel_weights(0.0, 2.0, "gaussian") == pytest.approx(1.0)
    assert gtwr.kernel_weights(2.0, 2.0, "gaussian") == pytest.approx(math.exp(-0.5))
    assert gtwr.kernel_weights(2.0, 2.0, "bisquare") == pytest.approx(0.0)
    assert gtwr.kernel_weights(1.0, 2.0, "epanechnikov") == pytest.approx(0.75)
    assert gtwr.kernel_weights(0.0, 2.0, "tricubic") == pytest.approx(1.0)
    assert gtwr.kernel_weights(3.0, 2.0, "bisquare") == pytest.approx(0.0)
    with pytest.raises(ValueError, match="Unknown kernel function"):
        gtwr.kernel_weights(1.0, 2.0, "unknown")


def test_spatiotemporal_distance():
    spatial = np.array([[0.0, 3.0], [3.0, 0.0]])
    temporal = np.array([[0.0, 4.0], [4.0, 0.0]])
    assert gtwr.spatiotemporal_distance(spatial, temporal, 0.0)[0, 1] == pytest.approx(
        3.0
    )
    assert gtwr.spatiotemporal_distance(spatial, temporal, 2.0)[0, 1] == pytest.approx(
        math.sqrt(73.0)
    )


def test_haversine_matrix_symmetry():
    coords = np.array([[0.0, 0.0], [0.0, 1.0], [1.0, 1.0]])
    dist = gtwr.spatial_distance_matrix(coords, spherical=True)
    assert np.allclose(dist, dist.T)
    assert dist[0, 1] == pytest.approx(111.19, rel=0.01)


def test_parse_time_values():
    values, unit = gtwr.parse_time_values(["2000", "2001", "2002"])
    assert unit == "numeric"
    assert np.allclose(values, [2000.0, 2001.0, 2002.0])
    values, unit = gtwr.parse_time_values(["2020-01-01", "2020-01-03", "2020-01-11"])
    assert unit == "days"
    assert np.allclose(values, [0.0, 2.0, 10.0])
    with pytest.raises(ValueError, match="mixes numeric and date/time values"):
        gtwr.parse_time_values(["2000", "2020-01-01"])
    with pytest.raises(ValueError, match="NULL or missing values"):
        gtwr.parse_time_values(["2000", "NULL"])


def test_local_regression_consistency_and_llo():
    coords, times, x1, x2, y = synthetic_data()
    Z, spatial, temporal = design(coords, times, x1, x2, y)
    dist = gtwr.spatiotemporal_distance(spatial, temporal, 3.0)
    beta, fitted, hat, b_xx = gtwr.local_regression(Z, dist, 30.0, "bisquare")
    _, loo_fitted, _, _ = gtwr.local_regression(
        Z, dist, 30.0, "bisquare", leave_one_out=True
    )
    assert beta.shape == (len(y), 3)
    assert np.allclose(fitted, np.einsum("np,np->n", Z[:, 1:], beta))
    assert np.isfinite(fitted).all()
    assert np.isfinite(hat).all()
    assert (hat >= 0).all()
    assert np.isfinite(b_xx).all()
    assert not np.allclose(fitted, loo_fitted)
    assert np.mean((y - loo_fitted) ** 2) > np.mean((y - fitted) ** 2)


def test_gtwr_captures_temporal_nonstationarity():
    coords, times, x1, x2, y = synthetic_data()
    Z, spatial, temporal = design(coords, times, x1, x2, y)
    # tau = 40 map units per time period gives a strong temporal localization
    dist = gtwr.spatiotemporal_distance(spatial, temporal, 40.0)
    result = gtwr.fit_gtwr(Z, dist, 35.0, "gaussian", ratio=40.0)
    early = result["beta"][times == 0, 1].mean()
    late = result["beta"][times == 5, 1].mean()
    assert late > early + 1.5
    assert result["r2"] > 0.9
    assert (result["se"] > 0).all()
    assert np.isfinite(result["aicc"])
    assert np.isclose(result["cv"], np.mean((y - result["loo_fitted"]) ** 2))


def test_optimize_bandwidth_and_adaptive():
    coords, times, x1, x2, y = synthetic_data(n_per_period=8, n_periods=4)
    Z, spatial, temporal = design(coords, times, x1, x2, y)
    for criterion in ("cv", "aicc"):
        bw, ratio, dist = gtwr.optimize_bandwidth(
            Z,
            spatial,
            temporal,
            "gaussian",
            criterion,
            adaptive=False,
            min_k=10,
            fixed_bw=None,
            fixed_ratio=None,
        )
        assert bw > 0
        assert ratio >= 0
        assert np.allclose(dist, gtwr.spatiotemporal_distance(spatial, temporal, ratio))
    k = 16
    h = gtwr.adaptive_bandwidths(dist, k)
    assert np.allclose(np.sort(dist, axis=1)[:, k - 1], h)
    beta, fitted, hat, _ = gtwr.local_regression(Z, dist, h, "bisquare", adaptive=True)
    assert np.isfinite(beta).all()
    assert np.isfinite(fitted).all()
    assert (hat > 0).all()


def test_safe_float():
    assert gtwr._safe_float(float("nan")) is None
    assert gtwr._safe_float(float("inf")) is None
    assert gtwr._safe_float(1.5) == 1.5
