cmake_minimum_required(VERSION 3.22)
project(v.gtwr LANGUAGES NONE)
include(build_addon)
build_addon(
    ${PROJECT_NAME}
    SOURCES v.gtwr.py
    DOCFILES v.gtwr.html v.gtwr.md
)
