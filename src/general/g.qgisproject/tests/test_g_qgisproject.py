"""Smoke tests for the g.qgisproject addon core (pytest)."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from compat import make_profile  # noqa: E402
from converter import ConvertOptions, grass_to_qgis, qgis_to_grass  # noqa: E402
from gxw import parse_gxw, validate_gxw  # noqa: E402


def test_profile_and_diagnostics():
    profile = make_profile(qgs_xml="<qgis version=\"3.44.14\"></qgis>",
                           grass_generation="grass8")
    assert "3.44" in str(profile.qgis_version)


def test_qgis_to_grass_roundtrip(tmp_path):
    qgs = tmp_path / "p.qgs"
    qgs.write_text(
        '<?xml version="1.0"?><qgis projectname="p" version="3.44.14">'
        '<projectlayers><maplayer type="raster"><id>r1</id>'
        '<layername>landuse</layername>'
        '<datasource>/grassdata/loc/PERMANENT/cellhd/landuse</datasource>'
        '<provider>grassraster</provider></maplayer></projectlayers>'
        '<layer-tree-group name=""></layer-tree-group></qgis>',
        encoding="utf-8")
    gxw = tmp_path / "p.gxw"
    xml, report = qgis_to_grass(
        str(qgs), {"database": "/grassdata", "location": "loc", "mapset": "PERMANENT"},
        str(gxw), ConvertOptions())
    assert validate_gxw(xml) == []
    assert gxw.is_file()
    assert report.items
    assert "/vector/" not in xml

    back = tmp_path / "back.qgs"
    back_xml, _ = grass_to_qgis(str(gxw), str(back), ConvertOptions())
    assert "projectlayers" in back_xml
    assert back.is_file()
