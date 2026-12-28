cmake_minimum_required(VERSION 3.22)
project(v.db.virtual LANGUAGES NONE)
include(build_addon)
build_addon(
    ${PROJECT_NAME}
    SOURCES v.db.virtual.py
    DOCFILES v.db.virtual.html v.db.virtual.md
)
