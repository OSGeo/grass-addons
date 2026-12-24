cmake_minimum_required(VERSION 3.22)
project(v.cartogram.continuous LANGUAGES NONE)

include(build_addon)

build_addon(
    ${PROJECT_NAME}
    SOURCES v.cartogram.continuous.py
    DOCFILES v.cartogram.continuous.html v.cartogram.continuous.md
)
