project(t.info.iso LANGUAGES NONE)

include(build_addon)

build_addon(
  ${PROJECT_NAME}
  SOURCES t.info.iso.py
  DOCFILES t.info.iso.html t.info.iso.md)
