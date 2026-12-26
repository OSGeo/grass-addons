cmake_minimum_required(VERSION 3.22)
project(v.hotspot LANGUAGES NONE)

include(build_addon)

build_addon(
    ${PROJECT_NAME}
    SOURCES v.hotspot.py
    DOCFILES v.hotspot.html v.hotspot.md
)
