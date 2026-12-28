"""Packaging and documentation tests for r.colors.palette."""

import ast
import re
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent.parent
NAME = "r.colors.palette"


def test_module_header_and_license():
    source = (MODULE_DIR / (NAME + ".py")).read_text(encoding="utf-8")
    ast.parse(source)
    assert re.search(r"#\s*%module", source)
    assert "# AUTHOR(S):    Xu Jian (徐健)" in source
    assert "# COPYRIGHT:    (C) 2026 Xu Jian" in source
    assert "GNU General Public" in source


def test_manuals_synced():
    md = (MODULE_DIR / (NAME + ".md")).read_text(encoding="utf-8")
    html = (MODULE_DIR / (NAME + ".html")).read_text(encoding="utf-8")
    assert md == html
    for section in ("DESCRIPTION", "EXAMPLE", "NOTES", "SEE ALSO", "AUTHOR"):
        assert "## " + section in md


def test_parser_declarations():
    source = (MODULE_DIR / (NAME + ".py")).read_text(encoding="utf-8")
    keys = re.findall(r"#\s*%[ \t]*key:[ \t]*([A-Za-z0-9_]+)", source)
    assert len(keys) >= 2


def test_build_files_present():
    for filename in ("Makefile", "CMakeLists.txt", "d_style_core.py"):
        assert (MODULE_DIR / filename).is_file()
