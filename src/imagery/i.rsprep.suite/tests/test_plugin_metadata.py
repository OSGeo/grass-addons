##############################################################################
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
##############################################################################
"""Official add-on layout, metadata, licence, SPDX and parser style tests."""

import json
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
META = json.load(open(os.path.join(ROOT, "metadata.json"), encoding="utf-8"))

AUTHOR = "LanQi"
ORG = "School of Gannan Normal University"
ADVISOR = "Associate Professor Wang Dehui from Gannan Normal University"
COPYRIGHT = "Copyright (C) 2026 LanQi (School of Gannan Normal University）"
PGM = "i.rsprep.suite"
LIBS = (
    "physac_core.py",
    "rsprep_auto.py",
    "rsprep_core.py",
    "rsprep_crs.py",
    "rsprep_fusion.py",
    "rsprep_sources.py",
)


def test_official_addon_layout():
    """A GRASS add-on lives in src/<category>/<tool>/ with flat sources."""
    for rel in (
        "Makefile",
        "CMakeLists.txt",
        "requirements.txt",
        PGM + ".py",
        PGM + ".md",
        PGM + ".html",
        "LICENSE",
        "metadata.json",
        "config",
        "tests",
    ):
        assert os.path.exists(os.path.join(ROOT, rel)), rel
    for lib in LIBS:
        assert os.path.isfile(os.path.join(ROOT, lib)), lib
    assert (
        len(
            [f for f in os.listdir(os.path.join(ROOT, "config")) if f.endswith(".json")]
        )
        == 50
    )
    assert META["modules"] == [PGM]
    assert META["entry_points"] == [PGM]
    assert len(META["libraries"]) == 6
    assert META["license"] == "GPL-2.0-or-later"
    assert META["copyright"] == COPYRIGHT
    assert META["author"] == AUTHOR
    assert META["organization"] == ORG
    assert META["advisor"] == ADVISOR


def test_license_file_is_gpl2():
    text = open(os.path.join(ROOT, "LICENSE"), encoding="utf-8").read()
    assert "GNU GENERAL PUBLIC LICENSE" in text
    assert "Version 2, June 1991" in text


def test_sources_carry_author_spdx_and_version():
    for name in (PGM + ".py",) + LIBS:
        head = open(os.path.join(ROOT, name), encoding="utf-8").read(2000)
        assert "AUTHOR(S):    " + AUTHOR in head, name
        assert "ORGANIZATION: " + ORG in head, name
        assert "ADVISOR:      " + ADVISOR in head, name
        assert "COPYRIGHT:    " + COPYRIGHT[len("Copyright ") :] in head, name
        assert "SPDX-FileCopyrightText: 2026 {} ({})".format(AUTHOR, ORG) in head, name
        assert head.index("SPDX-FileCopyrightText:") < head.index(
            "SPDX-License-Identifier:"
        )
        assert "SPDX-License-Identifier: GPL-2.0-or-later" in head, name
        assert "VERSION:      " + META["version"] in head, name


def test_parser_interface_follows_grass_style():
    module = open(os.path.join(ROOT, PGM + ".py"), encoding="utf-8").read()
    assert "#%module" not in module
    assert "# %module" in module
    assert "#%end" not in module
    assert "# %end" in module
    assert "# % label:" in module
    keywords = re.findall(r"^# % keyword:\s*(.+)$", module, re.MULTILINE)
    assert keywords == META["keywords"]
    assert keywords[0] == "imagery"
    assert module.count("# % guisection:") == 26
    assert 'if __name__ == "__main__":\n    sys.exit(main())\n' in module
    canonical = [
        "key",
        "type",
        "key_desc",
        "required",
        "multiple",
        "options",
        "label",
        "description",
        "descriptions",
        "answer",
        "guisection",
    ]
    blocks = re.findall(r"^# %option\n(.*?)^# %end\n", module, re.MULTILINE | re.DOTALL)
    assert len(blocks) == 21
    for body in blocks:
        keys = re.findall(r"^# % ([a-z_]+):", body, re.MULTILINE)
        assert [canonical.index(k) for k in keys] == sorted(
            canonical.index(k) for k in keys
        ), keys
    # Optional dependencies must not be imported before gs.parser().
    assert module.index("options, flags = gs.parser()") < module.index(
        "    _load_runtime()"
    )
    assert "import numpy as np" not in module


def test_official_makefile_and_cmake():
    makefile = open(os.path.join(ROOT, "Makefile"), encoding="utf-8").read()
    assert re.search(r"^MODULE_TOPDIR = \.\./\.\.$", makefile, re.MULTILINE)
    assert re.search(r"^PGM = i\.rsprep\.suite$", makefile, re.MULTILINE)
    assert "include $(MODULE_TOPDIR)/include/Make/Script.make" in makefile
    assert "default: script" in makefile
    assert "$(LIBS)" in makefile
    assert "$(PRESETS)" in makefile
    cmake = open(os.path.join(ROOT, "CMakeLists.txt"), encoding="utf-8").read()
    assert "project(i.rsprep.suite LANGUAGES NONE)" in cmake
    assert "include(build_addon)" in cmake
    assert "build_addon(" in cmake


def test_markdown_manual_follows_official_sections():
    md = open(os.path.join(ROOT, PGM + ".md"), encoding="utf-8").read()
    for section in (
        "## DESCRIPTION",
        "## NOTES",
        "## EXAMPLES",
        "## REFERENCES",
        "## SEE ALSO",
        "## AUTHORS",
    ):
        assert section in md, section
    assert AUTHOR in md
    assert ORG in md
    assert COPYRIGHT in md
    assert "[i.atcorr](i.atcorr.md)" in md
    assert "pip install numpy scipy rasterio" in md


def test_html_manual_matches_keywords_and_authors():
    text = open(os.path.join(ROOT, PGM + ".html"), encoding="utf-8").read()
    assert 'content="text/html; charset=utf-8"' in text
    assert 'href="grassdocs.css"' in text
    assert '<div id="container">' in text
    assert '<h2><a name="description">DESCRIPTION</a></h2>' in text
    assert '<h2><a name="authors">AUTHORS</a></h2>' in text
    assert '<hr class="header">' in text
    assert "<h2>SYNOPSIS</h2>" in text
    assert "--help" in text
    m = re.search(r"<h2>KEYWORDS</h2>\s*<p>([^<]+)</p>", text)
    assert m
    assert [k.strip() for k in m.group(1).split(",")] == META["keywords"]


def test_controlled_config_files_match_runtime_scope():
    import rsprep_sources as rs

    cfg_files = {
        n[:-5] for n in os.listdir(os.path.join(ROOT, "config")) if n.endswith(".json")
    }
    expected = set(rs.CONTROLLED_PRESETS) | (set(rs.GENERIC_FALLBACKS) - {"generic"})
    assert cfg_files == expected
    assert len(cfg_files) == 50
    assert META["source_scope_groups"] == len(rs.SOURCE_SCOPE)
    assert META["sensor_presets"] == len(rs.CONTROLLED_PRESETS)
    assert META["generic_fallback_presets"] == len(rs.GENERIC_FALLBACKS)
    assert rs._config_dir() == os.path.join(ROOT, "config")


def test_about_info_defaults():
    import rsprep_core as rc

    info = rc.about_info()
    assert info["author"] == AUTHOR
    assert info["organization"] == ORG
    assert info["advisor"] == ADVISOR
    assert info["version"] == META["version"]
    assert info["copyright"] == COPYRIGHT
    assert info["license"] == "GPL-2.0-or-later"
