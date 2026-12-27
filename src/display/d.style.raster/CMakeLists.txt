cmake_minimum_required(VERSION 3.22)
project(d.style.raster LANGUAGES NONE)
include(build_addon)
build_addon(
  ${PROJECT_NAME}
  SOURCES d.style.raster.py d_style_core.py
  DOCFILES d.style.raster.html d.style.raster.md
)
