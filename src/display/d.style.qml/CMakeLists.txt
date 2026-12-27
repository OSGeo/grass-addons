cmake_minimum_required(VERSION 3.22)
project(d.style.qml LANGUAGES NONE)
include(build_addon)
build_addon(
  ${PROJECT_NAME}
  SOURCES d.style.qml.py d_style_core.py
  DOCFILES d.style.qml.html d.style.qml.md
)
