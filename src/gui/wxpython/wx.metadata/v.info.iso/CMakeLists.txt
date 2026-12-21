project(v.info.iso LANGUAGES NONE)

include(build_addon)

build_addon(
  ${PROJECT_NAME}
  SOURCES v.info.iso.py
  DOCFILES v.info.iso.html v.info.iso.md)
