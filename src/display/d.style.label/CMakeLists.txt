cmake_minimum_required(VERSION 3.22)
project(d.style.label LANGUAGES NONE)
include(build_addon)
build_addon(
  ${PROJECT_NAME}
  SOURCES d.style.label.py d_style_core.py
  DOCFILES d.style.label.html d.style.label.md
)
