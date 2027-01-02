cmake_minimum_required(VERSION 3.22)
project(d.style.symbol LANGUAGES NONE)
include(build_addon)
build_addon(
  ${PROJECT_NAME}
  SOURCES d.style.symbol.py d_style_core.py
  DOCFILES d.style.symbol.html d.style.symbol.md
)
