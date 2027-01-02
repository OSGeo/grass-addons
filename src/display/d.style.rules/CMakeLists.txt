cmake_minimum_required(VERSION 3.22)
project(d.style.rules LANGUAGES NONE)
include(build_addon)
build_addon(
  ${PROJECT_NAME}
  SOURCES d.style.rules.py d_style_core.py
  DOCFILES d.style.rules.html d.style.rules.md
)
