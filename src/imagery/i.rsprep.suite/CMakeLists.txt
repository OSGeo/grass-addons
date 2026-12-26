project(i.rsprep.suite LANGUAGES NONE)

include(build_addon)

build_addon(
  ${PROJECT_NAME}
  SOURCES
    i.rsprep.suite.py
    physac_core.py
    rsprep_auto.py
    rsprep_core.py
    rsprep_crs.py
    rsprep_fusion.py
    rsprep_sources.py
  DOCFILES
    i.rsprep.suite.html
    i.rsprep.suite.md)

file(GLOB RSPREP_PRESETS CONFIGURE_DEPENDS
  "${CMAKE_CURRENT_SOURCE_DIR}/config/*.json")
add_files_to_etc_dir(${PROJECT_NAME}/config
  FILES ${RSPREP_PRESETS})
