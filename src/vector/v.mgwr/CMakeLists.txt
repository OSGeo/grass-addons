cmake_minimum_required(VERSION 3.22)

project(v.mgwr LANGUAGES NONE)

include(build_addon)

build_addon(
  ${PROJECT_NAME}
  SOURCES v.mgwr.py
  DOCFILES
    v.mgwr.html
    v.mgwr.md)
