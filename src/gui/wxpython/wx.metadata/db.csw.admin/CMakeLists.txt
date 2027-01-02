project(db.csw.admin LANGUAGES NONE)

include(build_addon)

build_addon(
  ${PROJECT_NAME}
  SOURCES db.csw.admin.py
  DOCFILES db.csw.admin.html db.csw.admin.md)
