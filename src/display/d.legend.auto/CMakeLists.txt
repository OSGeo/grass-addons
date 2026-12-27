cmake_minimum_required(VERSION 3.22)
project(d.legend.auto LANGUAGES NONE)
include(build_addon)
build_addon(
  ${PROJECT_NAME}
  SOURCES d.legend.auto.py d_style_core.py
  DOCFILES d.legend.auto.html d.legend.auto.md
)
