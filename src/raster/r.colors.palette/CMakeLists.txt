cmake_minimum_required(VERSION 3.22)
project(r.colors.palette LANGUAGES NONE)
include(build_addon)
build_addon(
  ${PROJECT_NAME}
  SOURCES r.colors.palette.py d_style_core.py
  DOCFILES r.colors.palette.html r.colors.palette.md
)
