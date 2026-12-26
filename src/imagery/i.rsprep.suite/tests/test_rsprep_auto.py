##############################################################################
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
##############################################################################
"""Tests for zero-touch data discovery and adaptive sensor configuration."""

import json
import os
import sys

import numpy as np
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from raster_io import write_tif

import rsprep_auto as ra
import rsprep_core as rc
import rsprep_mock as mock
from rsprep_mock import FakeGrass, call_addon, install_fake_grass, uninstall_fake_grass

S2_XML = """<n1:Level-1C_User_Product xmlns:n1="https://psd-14.sentinel2.eo.esa.int/PSD/User_Product_Level-1C.xsd">
  <n1:General_Info><SENSING_TIME>2024-06-01T10:20:30.000Z</SENSING_TIME></n1:General_Info>
  <n1:Geometric_Info><Tile_Angles><Mean_Sun_Angle>
    <ZENITH_ANGLE>28.0</ZENITH_ANGLE><AZIMUTH_ANGLE>145.0</AZIMUTH_ANGLE>
  </Mean_Sun_Angle></Tile_Angles></n1:Geometric_Info>
  <n1:Image_Data_Info><QUANTIFICATION_VALUE unit="none">10000</QUANTIFICATION_VALUE></n1:Image_Data_Info>
</n1:Level-1C_User_Product>"""

MTL = """GROUP = LANDSAT_METADATA_FILE
  SPACECRAFT_ID = "LANDSAT_8"
  SENSOR_ID = "OLI"
  DATE_ACQUIRED = "2024-06-01"
  SUN_ELEVATION = 55.0
  SUN_AZIMUTH = 140.0
  PRODUCT_LEVEL = "L1TP"
END_GROUP
"""


def _write_tif(path, arr, desc=""):
    write_tif(
        path, arr, origin=(500000.0, 4500000.0), res=10.0, crs="EPSG:32633", desc=desc
    )


@pytest.fixture(autouse=True)
def fake_grass():
    install_fake_grass()
    yield
    uninstall_fake_grass()


def test_discover_directory_mixed_layers_and_ancillary(tmp_path):
    for name in ("B2", "B3", "B4", "B8"):
        _write_tif(tmp_path / ("T50RNU_" + name + ".tif"), np.full((8, 8), 0.2))
        _write_tif(tmp_path / ("surf_true_" + name + ".tif"), np.full((8, 8), 0.1))
    (tmp_path / "MTD_MSIL1C.xml").write_text(S2_XML, encoding="utf-8")
    _write_tif(tmp_path / "SCL.tif", np.zeros((8, 8)))
    _write_tif(tmp_path / "dem.tif", np.full((8, 8), 120.0))
    _write_tif(tmp_path / "pan.tif", np.full((8, 8), 0.3))
    disc = ra.discover_scene(str(tmp_path))
    assert disc["kind"] == "directory"
    assert len(disc["paths"]) == 4
    assert all("surf_true" not in p for p in disc["paths"])
    assert len(disc["ignored_layers"]) >= 4
    assert disc["metadata"].endswith("MTD_MSIL1C.xml")
    assert disc["qa_type"] == "scl"
    assert disc["dem"]
    assert disc["pan"]


def test_detect_sensor_from_metadata_and_filenames(tmp_path):
    mtl = tmp_path / "LC08_L1TP_123045_MTL.txt"
    mtl.write_text(MTL, encoding="utf-8")
    s, conf, ev = ra.detect_sensor([], str(mtl))
    assert s == "landsat8_oli"
    assert conf > 0.9
    s2, conf2, _ = ra.detect_sensor(["S2A_MSIL1C_T50RNU_B04.tif"])
    assert s2 == "sentinel2_msi"
    assert conf2 > 0.9


def test_subset_band_mapping_and_adaptive_sensor_config(tmp_path):
    for name, wl in (("B2", 0.49), ("B3", 0.56), ("B4", 0.665), ("B8", 0.842)):
        _write_tif(
            tmp_path / ("T50RNU_" + name + ".tif"), np.full((8, 8), 0.2), desc=str(wl)
        )
    plan = ra.build_auto_plan(str(tmp_path))
    assert plan["sensor"] == "sentinel2_msi"
    assert plan["band_names"] == ["B2", "B3", "B4", "B8"]
    assert plan["wavelengths"] == [0.49, 0.56, 0.665, 0.842]
    cfg = plan["sensor_config"]
    assert len(cfg["bands"]) == 4
    assert cfg["wv_capable"] is False
    assert cfg["cirrus_um"] is None
    assert "wv" in plan["fallbacks"]


def test_canonical_band_order_despite_lexicographic_filenames(tmp_path):
    for name in ("B1", "B2", "B3", "B4", "B8", "B10"):
        _write_tif(tmp_path / ("T50RNU_" + name + ".tif"), np.full((8, 8), 0.2))
    plan = ra.build_auto_plan(str(tmp_path))
    expected = ["B1", "B2", "B3", "B4", "B8", "B10"]
    assert plan["band_names"] == expected
    assert [os.path.basename(p) for p in plan["discovery"]["paths"]] == [
        "T50RNU_" + n + ".tif" for n in expected
    ]


def test_product_level_detection_and_fallbacks(tmp_path):
    _write_tif(tmp_path / "S2A_L2A_B04.tif", np.full((8, 8), 0.15))
    meta = {"product_level": "L2A"}
    level = ra.detect_product_level(meta, [str(tmp_path / "S2A_L2A_B04.tif")])
    assert level["needs_calibration"] is False
    assert level["needs_atmospheric"] is False
    plan = ra.build_auto_plan(str(tmp_path))
    assert "calibrate" not in plan["steps"]
    assert "atmospheric" not in plan["steps"]
    for key in ("metadata", "topo", "pansharp", "geo", "qa_band"):
        assert key in plan["fallbacks"]


def test_zero_touch_auto_from_directory(tmp_path):
    data = tmp_path / "scene"
    data.mkdir()
    for name in ("B2", "B3", "B4", "B8"):
        _write_tif(data / ("T50RNU_" + name + ".tif"), np.full((12, 12), 0.20))
    (data / "MTD_MSIL1C.xml").write_text(S2_XML, encoding="utf-8")
    result = tmp_path / "results"
    call_addon("i.rsprep.suite", {"input": str(data), "output": str(result)})
    manifest = rc.load_scene_meta(str(result / "manifest.json"))
    assert manifest["sensor"] == "sentinel2_msi"
    assert manifest["band_names"] == ["B2", "B3", "B4", "B8"]
    assert len(manifest["exported_geotiffs"]) == 4
    assert all(os.path.isfile(p) for p in manifest["exported_geotiffs"])
    assert os.path.isfile(str(result / "auto_results_qa.json")) or any(
        "qa.json" in p for p in manifest["reports"]
    )
    prov_path = str(result / "manifest.json")
    assert "fallbacks" in rc.load_scene_meta(prov_path)


def test_auto_multi_scene_mosaic(tmp_path):
    dirs = []
    for k in (1, 2):
        d = tmp_path / ("scene{}".format(k))
        d.mkdir()
        for name in ("B2", "B3", "B4", "B8"):
            _write_tif(
                d / ("T50RNU_" + name + ".tif"), np.full((8, 8), 0.20 + 0.01 * k)
            )
        (d / "MTD_MSIL1C.xml").write_text(S2_XML, encoding="utf-8")
        dirs.append(str(d))
    result = tmp_path / "mosaic_results"
    call_addon("i.rsprep.suite", {"input": ";".join(dirs), "output": str(result)})
    manifest = rc.load_scene_meta(str(result / "manifest.json"))
    assert len(manifest["exported_geotiffs"]) == 4
    assert all(os.path.isfile(p) for p in manifest["exported_geotiffs"])
