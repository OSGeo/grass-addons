"""Check how wx.metadata profiles render citation and thesaurus dates."""

from pathlib import Path
import xml.etree.ElementTree as ET

import pytest
from jinja2 import Template

NS = {"gmd": "http://www.isotc211.org/2005/gmd"}


def _render_profile(profile, *, dates=(), keywords=()):
    profiles = Path(__file__).parents[1] / "profiles"
    template = Template((profiles / profile).read_text(encoding="utf-8"))
    metadata = {
        "identification": {
            "date": dates,
            "keywords": keywords,
            "extent": {"boundingBox": {}},
        },
        "referencesystem": None,
        "distribution": {},
        "dataquality": {},
    }
    return ET.fromstring(template.render(md=metadata, zip=zip))


@pytest.mark.parametrize(
    "profile", ["basicProfile.xml", "inspireProfile.xml", "temporalProfile.xml"]
)
@pytest.mark.parametrize("date_count", [0, 1, 2])
def test_citation_dates(profile, date_count):
    """Each citation should contain one date element per supplied date."""
    dates = [
        {"date": "2020-01-01", "type": "creation"},
        {"date": "2021-01-01", "type": "revision"},
    ][:date_count]
    root = _render_profile(profile, dates=dates)
    citations = root.findall(".//gmd:citation/gmd:CI_Citation", NS)
    assert len(citations) == 1
    codes = citations[0].findall("gmd:date//gmd:CI_DateTypeCode", NS)
    assert [code.get("codeListValue") for code in codes] == [
        date["type"] for date in dates
    ]


def test_inspire_thesaurus_date_type():
    """The thesaurus date type should appear once in the attribute and text."""
    keyword = {
        "keywords": ["Land cover"],
        "thesaurus": {
            "title": "INSPIRE themes",
            "date": "2020-01-01",
            "datetype": "publication",
        },
    }
    root = _render_profile("inspireProfile.xml", keywords=[keyword])
    code = root.find(".//gmd:thesaurusName//gmd:CI_DateTypeCode", NS)
    assert code is not None
    assert code.get("codeListValue") == "publication"
    assert code.text == "publication"
