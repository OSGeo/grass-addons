"""Packaging and documentation tests for r.colors.palette."""

import ast
import hashlib
import re
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent.parent
NAME = "r.colors.palette"


def test_module_header_and_license():
    source = (MODULE_DIR / (NAME + ".py")).read_text(encoding="utf-8")
    ast.parse(source)
    assert "# %module" in source
    assert "# AUTHOR(S):    Xu Jian (徐健)" in source
    assert "# COPYRIGHT:    (C) 2026 Xu Jian" in source
    assert "GNU General Public" in source
    assert "SPDX-License-Identifier: GPL-2.0-or-later" in source


def test_manuals_synced():
    md = (MODULE_DIR / (NAME + ".md")).read_bytes()
    html = (MODULE_DIR / (NAME + ".html")).read_bytes()
    assert md == html
    text = md.decode("utf-8")
    for section in ("DESCRIPTION", "EXAMPLE", "NOTES", "SEE ALSO", "AUTHOR"):
        assert "## " + section in text


def test_parser_declarations():
    source = (MODULE_DIR / (NAME + ".py")).read_text(encoding="utf-8")
    keys = re.findall(r"#\s*%\s*key:\s*([A-Za-z0-9_]+)", source)
    assert len(keys) >= 2


def test_build_files_and_self_contained_core():
    for filename in ("Makefile", "CMakeLists.txt", "d_style_core.py"):
        assert (MODULE_DIR / filename).is_file()
    core = (MODULE_DIR / "d_style_core.py").read_bytes()
    assert hashlib.md5(core).hexdigest() == "3b938d5b2cfebc65dfa19b2124a26d0e"
    assert "SPDX-License-Identifier: GPL-2.0-or-later" in core.decode("utf-8")
    makefile = (MODULE_DIR / "Makefile").read_text(encoding="utf-8")
    assert "ETCFILES = d_style_core.py" in makefile
    assert "\ninstall:" not in makefile
