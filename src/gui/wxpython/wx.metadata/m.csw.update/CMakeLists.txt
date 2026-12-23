project(m.csw.update LANGUAGES NONE)

include(build_addon)

build_addon(
  ${PROJECT_NAME}
  SOURCES m.csw.update.py
  DOCFILES m.csw.update.html m.csw.update.md)
