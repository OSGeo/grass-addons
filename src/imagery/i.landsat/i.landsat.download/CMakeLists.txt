project(i.landsat.download LANGUAGES NONE)

include(build_addon)

build_addon(
  ${PROJECT_NAME}
  SOURCES i.landsat.download.py
  DOCFILES
    i.landsat.download.html
    i.landsat.download.md)
