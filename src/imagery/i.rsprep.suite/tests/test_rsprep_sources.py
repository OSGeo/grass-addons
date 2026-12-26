##############################################################################
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
##############################################################################
"""Tests for universal satellite-source coverage and non-optical degradation."""

import json
import os
import sys

import numpy as np
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from raster_io import open_raster, write_tif

import rsprep_auto as ra
import rsprep_core as rc
import rsprep_sources as rs
from rsprep_mock import call_addon, install_fake_grass, uninstall_fake_grass


def _write_tif(path, arr, desc="", tags=None):
    write_tif(
        path,
        arr,
        origin=(500000.0, 4500000.0),
        res=10.0,
        crs="EPSG:32633",
        desc=desc,
        tags=tags,
    )


@pytest.fixture(autouse=True)
def fake_grass():
    install_fake_grass()
    yield
    uninstall_fake_grass()


def test_preset_library_covers_controlled_12_groups():
    """Only the 49 controlled presets + 3 generic fallback files are shipped."""
    controlled = rs.list_controlled_presets()
    assert len(controlled) == 49
    cfg_files = {n[:-5] for n in os.listdir(rs._CFG_DIR) if n.endswith(".json")}
    assert cfg_files == (set(controlled) | (set(rs.GENERIC_FALLBACKS) - {"generic"}))
    for name in (
        "sentinel2_msi",
        "sentinel2_l2a",
        "landsat8_oli",
        "landsat9_oli",
        "modis_terra",
        "modis_aqua",
        "viirs_npp",
        "generic_sar",
        "gfen1_pms",
        "gfen2_pms",
        "gfen4_pms",
        "gfen5_vims",
        "gfen6_wfv",
        "gfen7_mux",
        "zy1_02c",
        "zy2",
        "zy3_mux",
        "zy4_hsi",
        "hj1_ccd",
        "hj1_hsi",
        "hj2_ccd",
        "jilin1",
        "superview1",
        "beijing2",
        "beijing3",
        "tianhui1",
        "worldview2",
        "worldview3",
        "pleiades",
        "spot7",
        "rapideye",
        "skysat",
        "kompsat3",
        "quickbird",
        "generic_rgb",
        "generic_thermal",
        "generic_sar",
    ):
        assert name in controlled or name in rs.GENERIC_FALLBACKS, name
    for name in cfg_files:
        cfg = rc.load_sensor_config(name)
        assert cfg["bands"], name
        assert cfg.get("modality", "optical") in (
            "optical",
            "hyperspectral",
            "thermal",
            "sar",
        )
        assert cfg["sensor_altitude_m"] > 0
        for b in cfg["bands"]:
            assert 0.0 < float(b["wavelength_um"]) < 30.0


@pytest.mark.parametrize(
    ("alias", "expected"),
    [
        ("S2A_MSIL1C_20240601T102031_N0509_T50RNU", "sentinel2_msi"),
        ("S3A_OLCI_20240601", "sentinel3_olci"),
        ("S1A_IW_GRDH_1SDV_20240601", "generic_sar"),
        ("LC08_L1TP_123045_20240601", "landsat8_oli"),
        ("LC09_L1TP_123045_20240601", "landsat9_oli"),
        ("LE07_L1TP_123045_20240601", "landsat7_etm"),
        ("LT05_L1TP_123045_20240601", "landsat5_tm"),
        ("GF1_PMS1_E123.4_N31.2_20240601", "gfen1_pms"),
        ("GF6_WFV_E123.4_N31.2_20240601", "gfen6_wfv"),
        ("GF7_MUX_20240601", "gfen7_mux"),
        ("HJ1A_CCD1_20240601", "hj1_ccd"),
        ("HJ1A_HSI_20240601", "hj1_hsi"),
        ("ZY3_MUX_20240601", "zy3_mux"),
        ("JL1_GF_20240601", "jilin1"),
        ("SV1_20240601", "superview1"),
        ("FY3D_MERSI_20240601", "fengyun3_mersi"),
        ("HY1D_COCTS_20240601", "haiyang1_cocts"),
        ("ZH1_OHS_20240601", "zhuhai1_ohs"),
        ("CBERS4A_MUX_20240601", "cbers4a_mux"),
        ("WV3_20240601", "worldview3"),
        ("WV2_20240601", "worldview2"),
        ("QB_20240601", "quickbird"),
        ("GE01_20240601", "geoeye1"),
        ("PHR_20240601", "pleiades"),
        ("SPOT7_20240601", "spot7"),
        ("SKYSAT_20240601", "skysat"),
        ("RE_20240601", "rapideye"),
        ("KOMPSAT3A_20240601", "kompsat3a"),
        ("ALOS_AVNIR2_20240601", "alos_avnir2"),
        ("PSB_20240601", "planetscope"),
        ("SuperDove_20240601", "superdove"),
        ("AST_L1T_20240601", "aster_terra"),
        ("MOD09GA_20240601", "modis_terra"),
        ("MYD09GA_20240601", "modis_aqua"),
        ("VNP09GA_20240601", "viirs_npp"),
        ("EO1_Hyperion_20240601", "eo1_hyperion"),
        ("PRISMA_20240601", "prisma"),
        ("高分七号", "gfen7_mux"),
        ("吉林一号", "jilin1"),
        ("风云三号", "fengyun3_mersi"),
        ("Landsat 8 TIRS", "generic_thermal"),
    ],
)
def test_alias_catalogue(alias, expected):
    assert rs.alias_to_preset(alias) == expected


def test_detect_sensor_from_arbitrary_vendor_filenames():
    assert ra.detect_sensor(["GF6_WFV_E123.4_N31.2_20240601_B1.tif"])[0] == "gfen6_wfv"
    assert ra.detect_sensor(["HJ1A_CCD1_B2.tif"])[0] == "hj1_ccd"
    assert ra.detect_sensor(["ZY3_MUX_B3.tif"])[0] == "zy3_mux"
    assert ra.detect_sensor(["Oa01_400nm.tif"])[0] == "sentinel3_olci"
    assert ra.detect_sensor(["WV3_B1.tif"])[0] == "worldview3"
    assert ra.detect_sensor(["JF1_20240601_B1.tif"])[0] == "generic"


def test_real_sentinel2_short_names_still_resolve_to_sentinel2():
    names = ["l1c_B{:02d}.tif".format(i) for i in (2, 3, 4, 8, 9, 10, 11, 12)]
    names.append("l1c_B8A.tif")
    assert ra.detect_sensor(names)[0] == "sentinel2_msi"


def test_band_token_normalisation():
    assert ra._band_token("T50RNU_B02_10m.tif") == "B2"
    assert ra._band_token("T50RNU_B10_60m.tif") == "B10"
    assert ra._band_token("GF1_PMS1_E123_B4.tif") == "B4"
    assert ra._band_token("HJ1A_CCD1_B2.tif") == "B2"
    assert ra._band_token("PY_Mystery_B001.tif") == "B1"
    assert ra._band_token("S3A_Oa01_400.tif") == "Oa01"
    assert ra._band_token("VNP09GA_M1.tif") == "M1"
    assert ra._band_token("RGB_band_1.tif") == "B1"
    assert ra._band_token("unknown_ch2.tif") == "B2"


def test_gdal_wavelength_tags_drive_unknown_sensor(tmp_path):
    for i, wl in enumerate((0.490, 0.560, 0.665, 0.842, 0.865, 0.945), start=1):
        _write_tif(
            tmp_path / ("MYSTERY_B{}.tif".format(i)),
            np.full((8, 8), 0.2),
            tags={"CENTRALWAVELENGTH": str(int(wl * 1000)), "WAVELENGTH_UNIT": "nm"},
        )
    plan = ra.build_auto_plan(str(tmp_path))
    assert plan["sensor"] == "generic"
    assert plan["wavelengths"] == pytest.approx(
        [0.49, 0.56, 0.665, 0.842, 0.865, 0.945]
    )
    assert plan["sensor_config"]["wv_capable"] is True
    assert any("gdal:wavelength" in e for e in plan["source_profile"]["evidence"])


def test_envi_header_drives_hyperspectral_scene(tmp_path):
    n = 24
    wl = [round(0.400 + i * 0.02, 4) for i in range(n)]
    for i in range(1, n + 1):
        _write_tif(tmp_path / ("HYPER_B{:03d}.tif".format(i)), np.full((8, 8), 0.15))
    hdr = "ENVI\nsamples = 8\nlines = 8\nbands = {}\nwavelength units = Micrometers\nwavelength = {{{}}}\nsensor type = CustomImager\n".format(
        n, ", ".join(str(w) for w in wl)
    )
    (tmp_path / "HYPER_B001.hdr").write_text(hdr, encoding="utf-8")
    plan = ra.build_auto_plan(str(tmp_path))
    assert plan["modality"] == "hyperspectral"
    assert len(plan["wavelengths"]) == n
    # Hyperspectral Australian-style filenames already provide index-derived wavelengths,
    # while the ENVI header is parsed as an independent evidence source.
    parsed = rs.parse_envi_header(str(tmp_path / "HYPER_B001.hdr"))
    assert parsed["wavelengths_um"] == pytest.approx(wl)
    assert parsed["sensor_hint"] == "CustomImager"


def test_vendor_xml_metadata_parsing(tmp_path):
    xml = """<Product>
      <Satellite>WorldView-3</Satellite>
      <AcquisitionDateTime>2024-06-01T10:20:30Z</AcquisitionDateTime>
      <SunElevation>55.0</SunElevation>
      <SunAzimuth>140.0</SunAzimuth>
      <QuantificationValue>10000</QuantificationValue>
      <Bands>
        <Band id="B1"><CentralWavelength>0.425 um</CentralWavelength></Band>
        <Band id="B2"><CentralWavelength>0.480 um</CentralWavelength></Band>
      </Bands>
    </Product>"""
    p = tmp_path / "WV3_metadata.xml"
    p.write_text(xml, encoding="utf-8")
    meta = rs.parse_generic_metadata(str(p))
    assert meta["format"] == "vendor_xml"
    assert meta["sensor_hint"] == "WorldView-3"
    assert meta["sza_deg"] == pytest.approx(35.0)
    assert meta["solar_azimuth_deg"] == pytest.approx(140.0)
    assert meta["quantification"] == 10000.0
    assert meta["band_wavelengths"]["B1"] == pytest.approx(0.425)
    assert ra.detect_sensor(["WV3_B1.tif"], str(p))[0] == "worldview3"


def test_stac_json_metadata_parsing(tmp_path):
    obj = {
        "type": "Feature",
        "properties": {
            "datetime": "2024-06-01T10:00:00Z",
            "constellation": "planetscope",
            "view:sun_elevation": 60.0,
            "view:sun_azimuth": 135.0,
        },
        "bands": [
            {"name": "red", "center_wavelength": 0.665},
            {"name": "green", "center_wavelength": 0.560},
            {"name": "blue", "center_wavelength": 0.490},
            {"name": "nir", "center_wavelength": 0.865},
        ],
    }
    p = tmp_path / "scene.json"
    p.write_text(json.dumps(obj), encoding="utf-8")
    meta = rs.parse_generic_metadata(str(p))
    assert meta["format"] == "stac_json"
    assert meta["sensor_hint"] == "planetscope"
    assert meta["sza_deg"] == pytest.approx(30.0)
    assert meta["band_wavelengths"]["red"] == pytest.approx(0.665)


def test_unknown_four_band_scene_zero_touch_end_to_end(tmp_path):
    data = tmp_path / "custom"
    data.mkdir()
    for i, wl in enumerate((0.490, 0.560, 0.665, 0.842), start=1):
        _write_tif(
            data / ("CUSTOM_IMG_B{}.tif".format(i)),
            np.full((10, 10), 0.22),
            tags={"CENTRALWAVELENGTH": str(int(wl * 1000)), "WAVELENGTH_UNIT": "nm"},
        )
    result = tmp_path / "out"
    call_addon("i.rsprep.suite", {"input": str(data), "output": str(result)})
    manifest = rc.load_scene_meta(str(result / "manifest.json"))
    assert manifest["sensor"] == "generic"
    assert len(manifest["exported_geotiffs"]) == 4
    assert all(os.path.isfile(p) for p in manifest["exported_geotiffs"])
    assert manifest["wavelengths_um"] == pytest.approx([0.49, 0.56, 0.665, 0.842])


def test_sar_and_thermal_modality_degrade_gracefully(tmp_path):
    sar = tmp_path / "sar"
    sar.mkdir()
    for name in ("VV", "VH"):
        _write_tif(
            sar / ("S1A_IW_GRDH_20240601_{}.tif".format(name)), np.full((8, 8), -12.0)
        )
    plan = ra.build_auto_plan(str(sar))
    assert plan["modality"] == "sar"
    for step in ("atmospheric", "cloud", "calibrate", "pansharp"):
        assert step not in plan["steps"]
    result = tmp_path / "sar_out"
    call_addon("i.rsprep.suite", {"input": str(sar), "output": str(result)})
    manifest = rc.load_scene_meta(str(result / "manifest.json"))
    assert len(manifest["exported_geotiffs"]) == 2
    assert manifest["wavelengths_um"] == pytest.approx([0.0555, 0.0555])

    th = tmp_path / "thermal"
    th.mkdir()
    _write_tif(th / "LC08_L1TP_B10_TIRS.tif", np.full((8, 8), 300.0))
    plan_t = ra.build_auto_plan(str(th))
    assert plan_t["modality"] == "thermal"
    assert "atmospheric" not in plan_t["steps"]


def test_sentinel2_b10_b11_not_misclassified_as_thermal(tmp_path):
    """S2 B10 (1.375 um cirrus) / B11 (2.19 um SWIR) must stay optical."""
    import rsprep_sources as rsrc

    cfg = ra.load_sensor_config("sentinel2_msi")
    paths = ["l1c_B04.tif", "l1c_B08.tif", "l1c_B10.tif", "l1c_B11.tif"]
    modality, evidence = rsrc.detect_modality(paths, cfg=cfg)
    assert modality == "optical", evidence

    data = tmp_path / "s2"
    data.mkdir()
    for name in (
        "l1c_B02.tif",
        "l1c_B03.tif",
        "l1c_B04.tif",
        "l1c_B8A.tif",
        "l1c_B09.tif",
        "l1c_B10.tif",
        "l1c_B11.tif",
        "l1c_B12.tif",
    ):
        _write_tif(data / name, np.full((8, 8), 1000.0))
    plan = ra.build_auto_plan(str(data))
    assert plan["modality"] == "optical"
    assert "atmospheric" in plan["steps"]
    assert "cloud" in plan["steps"]


def test_controlled_source_scope_covers_requested_12_families():
    import rsprep_sources as rsrc

    expected = (
        "Sentinel-2 (ESA)",
        "Sentinel-1 (ESA)",
        "Landsat-8 / 9 (USGS/NASA)",
        "MODIS / VIIRS (NASA)",
        "高分系列 GF",
        "HJ 环境星",
        "ZY 资源卫星",
        "SAR 雷达影像",
        "高分辨率商业影像",
        "SPOT",
        "QuickBird",
        "无人机影像",
    )
    assert tuple(rsrc.SOURCE_SCOPE.keys()) == expected
    assert rsrc.source_group_of("sentinel2_msi") == "Sentinel-2 (ESA)"
    assert rsrc.source_group_of("landsat9_oli") == "Landsat-8 / 9 (USGS/NASA)"
    assert rsrc.source_group_of("hj2_ccd") == "HJ 环境星"
    assert rsrc.source_group_of("generic_rgb") == "无人机影像"
    assert rsrc.source_group_of("generic_sar") == "Sentinel-1 (ESA)"
    assert rsrc.source_group_of("sentinel3_olci") is None
    assert set(rsrc.list_controlled_presets()) == set(rsrc.CONTROLLED_PRESETS)
    assert "12" in rsrc.describe_source_scope() or len(rsrc.SOURCE_SCOPE) == 12
    for preset in rsrc.CONTROLLED_PRESETS:
        assert os.path.isfile(os.path.join(rsrc._CFG_DIR, preset + ".json")), preset


def test_controlled_scope_degrades_out_of_scope_and_keeps_archive():
    import rsprep_sources as rsrc

    # Archive compatibility (uncontrolled) is preserved
    assert rs.alias_to_preset("S3A_OLCI_20240601") == "sentinel3_olci"
    assert rs.alias_to_preset("LE07_L1TP_123045_20240601") == "landsat7_etm"
    # Runtime controlled scope rejects out-of-scope presets cleanly
    assert rs.alias_to_preset("S3A_OLCI_20240601", controlled=True) is None
    s3, _, ev = ra.detect_sensor(["S3A_Oa01_400nm.tif"], controlled=True)
    assert s3 == "generic"
    assert "outside_controlled_source_scope" in ev
    le7, _, ev2 = ra.detect_sensor(
        ["LE07_L1TP_123045_20240601_B4.tif"], controlled=True
    )
    assert le7 == "generic"
    assert "outside_controlled_source_scope" in ev2
    # In-scope families still resolve normally
    assert (
        ra.detect_sensor(["S2A_MSIL1C_T50RNU_B04.tif"], controlled=True)[0]
        == "sentinel2_msi"
    )
    assert (
        ra.detect_sensor(["LC09_L1TP_123045_20240601_B4.tif"], controlled=True)[0]
        == "landsat9_oli"
    )
    assert (
        ra.detect_sensor(["GF6_WFV_E123.4_N31.2_20240601_B1.tif"], controlled=True)[0]
        == "gfen6_wfv"
    )
    assert ra.detect_sensor(["SPOT7_20240601_B1.tif"], controlled=True)[0] == "spot7"
    assert ra.detect_sensor(["QB_20240601_B1.tif"], controlled=True)[0] == "quickbird"
    assert (
        ra.detect_sensor(["MOD09GA_20240601_B1.tif"], controlled=True)[0]
        == "modis_terra"
    )
    assert (
        ra.detect_sensor(["VNP09GA_20240601_M1.tif"], controlled=True)[0] == "viirs_npp"
    )
    assert ra.detect_sensor(["HJ1A_CCD1_B2.tif"], controlled=True)[0] == "hj1_ccd"
    assert ra.detect_sensor(["ZY3_MUX_B3.tif"], controlled=True)[0] == "zy3_mux"


def test_quality_profiles_and_lossless_geotiff(tmp_path):
    import rsprep_fusion as rf

    assert set(rf.QUALITY_PROFILES) == {"fast", "standard", "research"}
    assert rf.quality_opts("research")["compression"] == "DEFLATE"
    assert rf.quality_opts("research")["predictor"] == 3
    assert rf.quality_opts("research")["tiled"] is True
    assert rf.quality_opts("unknown") == rf.QUALITY_PROFILES["research"]

    a = np.linspace(0.0, 1.0, 64 * 64, dtype=np.float32).reshape(64, 64)
    p = tmp_path / "scientific.tif"
    rf._write_geotiff(
        str(p),
        a,
        {},
        tags={
            "SENSOR": "sentinel2_msi",
            "QUALITY": "research",
            "UNITS": "dimensionless surface reflectance (0-1)",
        },
        band_desc="surface_reflectance B4 (0.665 um)",
        quality="research",
    )
    with open_raster(p) as src:
        assert src.dtypes == ("float32",)
        comp = getattr(src, "compress", None) or getattr(src, "compression", None)
        assert "deflate" in str(comp).lower()
        assert src.descriptions[0] == "surface_reflectance B4 (0.665 um)"
        assert src.tags()["SENSOR"] == "sentinel2_msi"
        assert src.tags()["QUALITY"] == "research"
        assert np.array_equal(src.read(1), a)


def test_output_spec_matches_measured_geotiff(tmp_path):
    """Declared layout must mirror the actual GeoTIFF, not requested flags.

    GDAL collapses a single 256x256 block into a stripped TIFF and builds
    overviews only for scenes >= 1024 px; both facts must be reported honestly.
    """
    import rsprep_fusion as rf

    opts = rf.quality_opts("research")
    for size, expected_tiled in ((64, True), (256, False)):
        a = np.linspace(0.0, 1.0, size * size, dtype=np.float32).reshape(size, size)
        p = tmp_path / ("scene_{}.tif".format(size))
        rf._write_geotiff(str(p), a, {}, quality="research")
        spec = rf._probe_output_spec(
            [str(p)], (size, size, 1), opts, 10.0, "EPSG:32650"
        )
        assert spec["compression"] == "DEFLATE"
        assert spec["predictor"] == 3
        assert spec["tiled"] is expected_tiled
        assert spec["overviews"] is False
        assert spec["requested_tiled"] is True
        assert spec["requested_overviews"] is True
        assert spec["dtype"] == "float32"
        assert spec["rows"] == size
        assert spec["cols"] == size


def test_probe_geotiff_spec_reports_reprojected_grid(tmp_path):
    """After cross-CRS reprojection the probed spec must reflect the new grid."""
    import rsprep_fusion as rf

    p = tmp_path / "reprojected.tif"
    a = np.full((57, 63), 0.25, dtype=np.float32)
    write_tif(
        p,
        a,
        origin=(629992.27, 228513.78),
        res=238.2953,
        crs="EPSG:32119",
        nodata=None,
        compress="DEFLATE",
        predictor=3,
    )
    spec = rf.probe_geotiff_spec(str(p))
    assert spec["crs"] == "EPSG:32119"
    assert spec["rows"] == 57
    assert spec["cols"] == 63
    assert abs(spec["resolution_m"] - 238.2953) < 1e-3
    assert spec["compression"] == "DEFLATE"
    assert spec["predictor"] == 3


def test_ensure_gdal_data_locates_vrt_schema(tmp_path, monkeypatch):
    """Old GRASS sessions without GDAL_DATA must still avoid the VRT schema warning."""
    import rsprep_fusion as rf

    schema_dir = tmp_path / "share" / "gdal"
    schema_dir.mkdir(parents=True)
    (schema_dir / "gdalvrt.xsd").write_text("<schema/>", encoding="utf-8")
    monkeypatch.delenv("GDAL_DATA", raising=False)
    monkeypatch.setenv("OSGEO4W_ROOT", str(tmp_path))
    found = rf._ensure_gdal_data()
    assert found == str(schema_dir)
    assert os.path.isfile(os.path.join(found, "gdalvrt.xsd"))
    assert os.environ["GDAL_DATA"] == found
    monkeypatch.delenv("GDAL_DATA", raising=False)
