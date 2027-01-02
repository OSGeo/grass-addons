cmake_minimum_required(VERSION 3.22)
project(d.style.arcgis LANGUAGES NONE)
include(build_addon)
build_addon(
  ${PROJECT_NAME}
  SOURCES d.style.arcgis.py d_style_core.py
  DOCFILES d.style.arcgis.html d.style.arcgis.md
)
