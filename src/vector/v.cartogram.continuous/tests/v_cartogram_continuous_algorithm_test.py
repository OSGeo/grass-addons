"""Unit tests for the diffusion cartogram core algorithm, without GRASS."""

import importlib.util
import pathlib

import numpy as np

MODULE_PATH = pathlib.Path(__file__).resolve().parents[1] / "v.cartogram.continuous.py"
SPEC = importlib.util.spec_from_file_location("v_cartogram_continuous", MODULE_PATH)
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


def polygon_area(points):
    """Shoelace area of a closed ring."""
    p = np.asarray(points, dtype=np.float64)
    x, y = p[:, 0], p[:, 1]
    return 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def boundary_samples(x0, y0, x1, y1, per_edge=40):
    """Densely sampled counter-clockwise rectangle boundary."""
    pts = []
    for t in np.linspace(0, 1, per_edge, endpoint=False):
        pts.append((x0 + t * (x1 - x0), y0))
    for t in np.linspace(0, 1, per_edge, endpoint=False):
        pts.append((x1, y0 + t * (y1 - y0)))
    for t in np.linspace(0, 1, per_edge, endpoint=False):
        pts.append((x1 - t * (x1 - x0), y1))
    for t in np.linspace(0, 1, per_edge, endpoint=False):
        pts.append((x0, y1 - t * (y1 - y0)))
    return np.asarray(pts, dtype=np.float64)


def test_four_regions():
    n = 128
    xmin, ymin, xmax, ymax = 0.0, 0.0, 4.0, 4.0
    dx = (xmax - xmin) / n
    dy = (ymax - ymin) / n
    xs = xmin + (np.arange(n) + 0.5) * dx
    ys = ymin + (np.arange(n) + 0.5) * dy
    region_id = np.array(
        [(0 if x < 2 else 1) + (0 if y < 2 else 2) for y in ys for x in xs]
    ).reshape(n, n)

    targets = np.array([1.0, 2.0, 3.0, 4.0])
    density = np.zeros((n, n))
    cell_area = dx * dy
    for rid, val in enumerate(targets):
        mask = region_id == rid
        density[mask] = val / (mask.sum() * cell_area)

    cart = mod.DiffusionCartogram(
        density,
        xmin,
        ymin,
        xmax,
        ymax,
        blur=1.0,
        tolerance=0.1,
        max_time=10.0,
        steps=150,
        floor=0.01,
    )
    assert cart.final_cv <= 0.001 + 1e-6

    boxes = [(0, 0, 2, 2), (2, 0, 4, 2), (0, 2, 2, 4), (2, 2, 4, 4)]
    areas = []
    for (x0, y0, x1, y1), target in zip(boxes, targets):
        area = polygon_area(cart.transform(boundary_samples(x0, y0, x1, y1)))
        areas.append(area)
        expected = target / targets.sum() * (xmax - xmin) * (ymax - ymin)
        err = (area - expected) / expected * 100.0
        assert abs(err) < 5.0
    assert abs(sum(areas) - (xmax - xmin) * (ymax - ymin)) < 0.1

    shared = cart.transform([[2.0, 1.0], [2.0, 3.0], [1.0, 2.0]])
    assert np.all(np.isfinite(shared))


def test_shifted_origin_and_strong_contrast():
    """Verify non-zero bounding-box origin and a 1:10 target-value ratio."""
    n = 96
    xmin, ymin, xmax, ymax = 1000.0, 2000.0, 1004.0, 2004.0
    dx = (xmax - xmin) / n
    dy = (ymax - ymin) / n
    xs = xmin + (np.arange(n) + 0.5) * dx
    ys = ymin + (np.arange(n) + 0.5) * dy
    rid = np.array(
        [
            (0 if x < xmin + 2 else 1) + (0 if y < ymin + 2 else 2)
            for y in ys
            for x in xs
        ]
    ).reshape(n, n)
    targets = np.array([1.0, 1.0, 1.0, 10.0])
    density = np.zeros((n, n))
    for r, val in enumerate(targets):
        mask = rid == r
        density[mask] = val / (mask.sum() * dx * dy)

    cart = mod.DiffusionCartogram(
        density,
        xmin,
        ymin,
        xmax,
        ymax,
        blur=1.0,
        tolerance=0.1,
        max_time=10.0,
        steps=150,
        floor=0.01,
    )
    boxes = [
        (xmin, ymin, xmin + 2, ymin + 2),
        (xmin + 2, ymin, xmax, ymin + 2),
        (xmin, ymin + 2, xmin + 2, ymax),
        (xmin + 2, ymin + 2, xmax, ymax),
    ]
    errs = []
    for (x0, y0, x1, y1), target in zip(boxes, targets):
        area = polygon_area(cart.transform(boundary_samples(x0, y0, x1, y1)))
        expected = target / targets.sum() * 16.0
        errs.append((area - expected) / expected * 100.0)
    assert all(abs(e) < 10.0 for e in errs)


def test_ascii_warp():
    text = """ORGANIZATION: Test
WEST EDGE:     0.000000
EAST EDGE:     4.000000
SOUTH EDGE:    0.000000
NORTH EDGE:    4.000000
MAP THRESH:    0.500000
VERTI:
B  4
 0 0
 4 0
 4 4
 0 4
C  1 1
 2 2
 1 20
"""
    warped, minx, miny, maxx, maxy = mod.warp_grass_ascii(text, lambda p: p * 2 + 1)
    assert "1 21" not in warped
    assert "1 20" in warped
    assert "C  1 1" in warped
    assert abs(minx - 1.0) < 1e-9
    assert abs(maxx - 9.0) < 1e-9
    assert "WEST EDGE:     1.0000000000" in warped
