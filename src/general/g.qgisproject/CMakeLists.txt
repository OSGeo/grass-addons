cmake_minimum_required(VERSION 3.22)

project(g.qgisproject LANGUAGES NONE)

include(build_addon)

add_files_to_etc_dir(
  ${PROJECT_NAME}
  FILES
    compat.py
    styles.py
    gxw.py
    qgs_reader.py
    converter.py)

build_addon(
  ${PROJECT_NAME}
  SOURCES ${PROJECT_NAME}.py
  DOCFILES
    ${PROJECT_NAME}.html
    ${PROJECT_NAME}.md)
