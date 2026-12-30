"""Check that wx.metadata profiles produce well-formed XML for citation dates."""

from pathlib import Path
import xml.etree.ElementTree as ET

import pytest
from jinja2 import Template


@pytest.mark.parametrize(
    "profile", ["basicProfile.xml", "inspireProfile.xml", "temporalProfile.xml"]
)
@pytest.mark.parametrize("date_count", [0, 1, 2])
def test_citation_dates(profile, date_count):
    """Each citation should contain one date element per supplied date."""
    profiles = Path(__file__).parents[1] / "profiles"
    template = Template((profiles / profile).read_text(encoding="utf-8"))
    dates = [
        {"date": "2020-01-01", "type": "creation"},
        {"date": "2021-01-01", "type": "revision"},
    ][:date_count]
    metadata = {
        "identification": {"date": dates, "extent": {"boundingBox": {}}},
        "referencesystem": None,
        "distribution": {},
        "dataquality": {},
    }
    xml = template.render(md=metadata, zip=zip)
    root = ET.fromstring(xml)
    ns = {"gmd": "http://www.isotc211.org/2005/gmd"}
    citations = root.findall(".//gmd:citation/gmd:CI_Citation", ns)
    assert len(citations) == 1
    codes = citations[0].findall("gmd:date//gmd:CI_DateTypeCode", ns)
    assert [code.get("codeListValue") for code in codes] == [
        date["type"] for date in dates
    ]
