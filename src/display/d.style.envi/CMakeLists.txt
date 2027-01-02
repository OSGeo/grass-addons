cmake_minimum_required(VERSION 3.22)
project(d.style.envi LANGUAGES NONE)
include(build_addon)
build_addon(
  ${PROJECT_NAME}
  SOURCES d.style.envi.py d_style_core.py
  DOCFILES d.style.envi.html d.style.envi.md
)
