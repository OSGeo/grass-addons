"""Unit tests for the GRASS-independent spatial statistics core."""

import importlib.util
import math
from pathlib import Path

import numpy as np
import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / "v.hotspot.py"
SPEC = importlib.util.spec_from_file_location("v_hotspot", MODULE_PATH)
v_hotspot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(v_hotspot)

# 2x2 rook adjacency: 1-2, 1-3, 2-4, 3-4 (0-based: 0-1, 0-2, 1-3, 2-3)
ROOK_EDGES = [(0, 1), (0, 2), (1, 3), (2, 3)]
X = np.array([1.0, 2.0, 3.0, 4.0])


def test_rook_weights_row_standardization():
    weights = v_hotspot.SpatialWeights(
        4, ROOK_EDGES, standardize="row", symmetric=True
    )
    assert weights.nnz == 8
    assert np.allclose(weights.row_sum, np.ones(4))
    assert weights.s0 == pytest.approx(4.0)
    assert np.allclose(weights.multiply(np.ones(4)), np.ones(4))


def test_global_morans_i_matches_direct_formula():
    weights = v_hotspot.SpatialWeights(
        4, ROOK_EDGES, standardize="row", symmetric=True
    )
    mat = np.zeros((4, 4))
    for a, b in ROOK_EDGES:
        mat[a, b] = mat[b, a] = 0.5
    centered = X - X.mean()
    z = centered / math.sqrt(np.mean(centered**2))
    expected_i = (z @ mat @ z) / mat.sum()
    result = v_hotspot.global_morans_i(X, weights)
    assert result["morans_i"] == pytest.approx(expected_i)
    assert -1.0 <= result["morans_i"] <= 2.0
    assert result["expected_i"] == pytest.approx(-1.0 / 3.0)


def test_local_moran_and_getis_ord_gi_star_match_direct_formula():
    weights = v_hotspot.SpatialWeights(
        4, ROOK_EDGES, standardize="row", symmetric=True
    )
    gi_weights = v_hotspot.SpatialWeights(
        4, ROOK_EDGES, standardize="row", symmetric=True, diagonal=True
    )
    local = v_hotspot.local_statistics(X, weights, gi_weights)

    w_binary = np.zeros((4, 4))
    for a, b in ROOK_EDGES:
        w_binary[a, b] = w_binary[b, a] = 1.0
    w = w_binary / w_binary.sum(axis=1)[:, None]
    w_star = w_binary + np.eye(4)
    w_star = w_star / w_star.sum(axis=1)[:, None]
    row_sum = w_star.sum(axis=1)
    row_sumsq = (w_star**2).sum(axis=1)
    mean = X.mean()
    sd = math.sqrt(np.mean((X - mean) ** 2))
    z = (X - mean) / sd
    expected_lisa = z * (w @ z)
    expected_gi = (w_star @ X - mean * row_sum) / (
        sd * np.sqrt((4 * row_sumsq - row_sum**2) / 3)
    )
    assert np.allclose(local["z_score"], z)
    assert np.allclose(local["lisa_i"], expected_lisa)
    assert np.allclose(local["gi_z"], expected_gi)


def test_permutation_test_reproducible_and_bounded():
    weights = v_hotspot.SpatialWeights(
        4, ROOK_EDGES, standardize="row", symmetric=True
    )
    gi_weights = v_hotspot.SpatialWeights(
        4, ROOK_EDGES, standardize="row", symmetric=True, diagonal=True
    )
    local = v_hotspot.local_statistics(X, weights, gi_weights)
    first = v_hotspot.permutation_test(
        X, weights, gi_weights, local, permutations=199, seed=7
    )
    second = v_hotspot.permutation_test(
        X, weights, gi_weights, local, permutations=199, seed=7
    )
    assert np.allclose(first["lisa_p"], second["lisa_p"])
    assert np.allclose(first["gi_p"], second["gi_p"])
    assert 1.0 / 200 <= first["global_p_perm"] <= 1.0
    assert np.all(first["lisa_p"] >= 1.0 / 200)
    assert np.all(first["gi_p"] <= 1.0)


def test_permutations_zero_skips_local_test():
    weights = v_hotspot.SpatialWeights(
        4, ROOK_EDGES, standardize="row", symmetric=True
    )
    gi_weights = v_hotspot.SpatialWeights(
        4, ROOK_EDGES, standardize="row", symmetric=True, diagonal=True
    )
    local = v_hotspot.local_statistics(X, weights, gi_weights)
    perm = v_hotspot.permutation_test(
        X, weights, gi_weights, local, permutations=0
    )
    assert np.all(perm["lisa_p"] == 1.0)
    assert np.all(perm["gi_p"] == 1.0)


def test_cluster_and_hotspot_classification():
    z = np.array([1.0, -1.0, 1.0, -1.0, 1.0])
    lisa_i = np.array([1.0, 1.0, -1.0, -1.0, 1.0])
    p = np.array([0.01, 0.01, 0.01, 0.01, 0.5])
    assert v_hotspot.classify_clusters(z, lisa_i, p) == [
        "HH",
        "LL",
        "HL",
        "LH",
        "NS",
    ]
    gi_z = np.array([2.0, -2.0, 0.5])
    gi_p = np.array([0.01, 0.01, 0.5])
    assert v_hotspot.classify_hotspots(gi_z, gi_p) == ["Hot", "Cold", "NS"]


def test_knn_weights_asymmetric():
    coords = np.array([[0.0, 0.0], [1.0, 0.0], [2.0, 0.0], [10.0, 0.0]])
    weights = v_hotspot.SpatialWeights(
        4, v_hotspot._build_knn_edges(coords, 1), standardize="row"
    )
    assert np.allclose(weights.row_sum, np.ones(4))
    assert weights.nnz == 4
    assert weights.row_sum.shape == (4,)
