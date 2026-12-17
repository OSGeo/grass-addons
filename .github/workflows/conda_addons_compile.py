############################################################################
#
# MODULE:    conda_addons_compile.py
# AUTHOR(S): Vaclav Petras
# PURPOSE:   Compile the addons for GRASS from a conda package
#
# SPDX-FileCopyrightText: 2026 Vaclav Petras
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
#
#############################################################################

"""Compile all addons with CMake against GRASS from a conda package

Run in a GRASS session of the conda environment with the compiler set up:

    grass --tmp-project XY --exec python conda_addons_compile.py SRC DST

SRC is the src directory of grass-addons. DST receives what
windows_addons_compile.sh makes for OSGeo4W: one directory per compiled
addon with the tree g.extension unpacks into the addon directory, and logs
with one log per addon and index.log. Only addons with a CMakeLists.txt
are compiled.
"""

import concurrent.futures
import os
import shutil
import subprocess
import sys
from pathlib import Path


def move_batch_files(install):
    """Move the batch files of the Python tools from scripts to bin

    On Windows, GRASS has only the bin directory of the addons on PATH, while
    the CMake build of GRASS 8.6 installs the batch files next to the scripts.
    The path to the script in a batch file is relative to the batch file, so
    it is changed to match.
    """
    for batch_file in install.glob("scripts/*.bat"):
        (install / "bin").mkdir(exist_ok=True)
        (install / "bin" / batch_file.name).write_bytes(
            batch_file.read_bytes().replace(b"%~dp0", b"%~dp0..\\scripts\\")
        )
        batch_file.unlink()


def compile_addon(source, work, destination, cmake_options):
    """Configure, build and install one addon, return True on success"""
    name = source.name
    install = destination / name
    steps = [
        [
            "cmake",
            "-G",
            "Ninja",
            "-S",
            source,
            "-B",
            work / name,
            f"-DCMAKE_INSTALL_PREFIX={install.as_posix()}",
            *cmake_options,
        ],
        ["cmake", "--build", work / name],
        ["cmake", "--install", work / name],
    ]
    with open(
        destination / "logs" / f"{name}.log", "w", encoding="utf-8", errors="replace"
    ) as log:
        success = True
        for command in steps:
            log.write(f"$ {' '.join(str(item) for item in command)}\n")
            log.flush()
            if subprocess.run(
                command, stdout=log, stderr=subprocess.STDOUT, check=False
            ).returncode:
                success = False
                break
        if success and not any(path.is_file() for path in install.rglob("*")):
            # g.extension would install an empty ZIP file as a success.
            log.write("No files were installed.\n")
            success = False
    shutil.rmtree(work / name, ignore_errors=True)
    if success:
        move_batch_files(install)
    else:
        # A failed addon is not packaged, so that g.extension fails to
        # download it instead of installing an addon without its tools.
        shutil.rmtree(install, ignore_errors=True)
    return success


def main():
    source = Path(sys.argv[1]).resolve()
    destination = Path(sys.argv[2]).resolve()
    work = destination.parent / "addons-build"
    (destination / "logs").mkdir(parents=True)

    # Modeled on what g.extension passes to cmake for an addon.
    prefix = Path(os.environ["CONDA_PREFIX"], "Library")
    gisbase = Path(os.environ["GISBASE"])
    cmake_options = [
        "-DCMAKE_BUILD_TYPE=Release",
        f"-DCMAKE_PREFIX_PATH={(prefix / 'lib' / 'cmake').as_posix()};{prefix.as_posix()}",
        f"-DCMAKE_MODULE_PATH={(gisbase / 'etc' / 'cmake').as_posix()}",
        f"-DPython3_EXECUTABLE={Path(sys.executable).as_posix()}",
        "-DSOURCE_URL=https://github.com/OSGeo/grass-addons/tree/grass8/src/",
    ]

    # The GUI addons are one level deeper than the others.
    addons = sorted(
        path.parent
        for pattern in ("*/*/CMakeLists.txt", "gui/wxpython/*/CMakeLists.txt")
        for path in source.glob(pattern)
    )
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        results = list(
            pool.map(
                lambda addon: compile_addon(addon, work, destination, cmake_options),
                addons,
            )
        )
    shutil.rmtree(work, ignore_errors=True)

    # The format of the lines is the one of windows_addons_compile.sh.
    with open(destination / "logs" / "index.log", "w", encoding="utf-8") as index:
        for addon, success in zip(addons, results):
            name = addon.relative_to(source).as_posix()
            index.write(f"{name:<30}{'SUCCESS' if success else 'FAILED'}\n")


if __name__ == "__main__":
    main()
