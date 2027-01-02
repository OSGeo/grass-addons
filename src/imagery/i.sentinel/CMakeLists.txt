cmake_minimum_required(VERSION 3.22)

project(i.sentinel LANGUAGES NONE)

include(build_addon)

build_addon(
  ${PROJECT_NAME}
  ADDONS
    i.sentinel.coverage
    i.sentinel.download
    i.sentinel.import
    i.sentinel.mask
    i.sentinel.parallel.download
    i.sentinel.preproc
    i.sentinel3.import
  DOCFILES
    i.sentinel.html
    i.sentinel.md)
