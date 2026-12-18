"""Tests for the v.stream.profiler addon without plotting."""

import numpy as np
import pytest

from grass.tools import ToolError


def test_profile_without_window(profiler, tmp_path):
    """The averaging window is optional."""
    outfile = tmp_path / "original.txt"
    profiler.tools.v_stream_profiler(
        cat=1,
        streams="streams",
        elevation="elevation",
        outstream="profile",
        outfile_original=outfile,
    )

    x, east, north = np.loadtxt(outfile, skiprows=1, unpack=True)
    assert east.tolist() == [10, 20, 30, 30, 40, 50, 60]
    assert north.tolist() == [90, 80, 70, 70, 60, 50, 40]
    assert x == pytest.approx(np.array([0, 1, 2, 2, 3, 4, 5]) * 200**0.5)
    assert profiler.tools.v_info(map="profile", flags="t", format="json")["lines"] == 2


def test_profile_with_window(profiler, tmp_path):
    """The window is a distance, not a raster map."""
    outfile = tmp_path / "smoothed.txt"
    profiler.tools.v_stream_profiler(
        cat=1,
        streams="streams",
        elevation="elevation",
        window=30,
        outfile_smoothed=outfile,
    )

    x = np.loadtxt(outfile, skiprows=1)[:, 0]
    assert x == pytest.approx([15, 45, 5 * 200**0.5 - 15])


def test_upstream_is_an_error(profiler):
    """Upstream profiles are not implemented."""
    with pytest.raises(ToolError, match="not implemented"):
        profiler.tools.v_stream_profiler(cat=1, streams="streams", direction="upstream")


def test_smoothed_output_needs_window(profiler, tmp_path):
    """There is nothing to smooth without a window."""
    with pytest.raises(ToolError, match=r"requires.*window"):
        profiler.tools.v_stream_profiler(
            cat=1, streams="streams", outfile_smoothed=tmp_path / "smoothed.txt"
        )
