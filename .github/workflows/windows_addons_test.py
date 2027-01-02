#############################################################################
#
# MODULE:    windows_addons_test.py
# PURPOSE:   Run the pytest tests of the addons compiled for Windows
#
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
#
#############################################################################

"""Run the pytest tests of the addons compiled for Windows

Usage: windows_addons_test.py PACKAGES SOURCE ADDONS
"""

import os
import subprocess
import sys
import zipfile
from pathlib import Path

SKIP = {
    "raster/r.estimap.recreation": "needs network",
    "raster/r.stream.variables": "shell script",
    "raster/r.dem/r.dem.icp": "does not compile",
    "raster/r.dem/r.dem.nk": "does not compile",
    "raster/r.centroids": "v.out.ascii output parsing fails",
    "vector/v.profile.points": "v.out.ascii output parsing fails",
    "imagery/i.sentinel/i.sentinel3.import": "runs a script with a shebang",
}
PYTEST_ARGS = {"vector/v.in.ags": ["-k", "not TestIntegration"]}


def main():
    packages, source, addons = (Path(arg).resolve() for arg in sys.argv[1:4])

    addons.mkdir(parents=True, exist_ok=True)
    for package in packages.glob("*.zip"):
        if package.name != "logs.zip":
            with zipfile.ZipFile(package) as archive:
                archive.extractall(addons)

    env = os.environ.copy()
    env["GRASS_ADDON_BASE"] = str(addons)
    env["PATH"] = os.pathsep.join(
        [str(addons / "bin"), str(addons / "scripts"), env.get("PATH", "")]
    )
    python_paths = [str(path) for path in (addons / "etc").glob("*.*")]
    python_paths.append(env.get("PYTHONPATH", ""))
    env["PYTHONPATH"] = os.pathsep.join(python_paths)

    failed = []
    for tests in sorted(source.rglob("tests")):
        addon = tests.parent.relative_to(source).as_posix()
        name = tests.parent.name
        if addon in SKIP:
            print(f"Skipping {addon}: {SKIP[addon]}")
            continue
        if not any((addons / "bin").glob(f"{name}.*")) and not any(
            (addons / "scripts").glob(f"{name}*")
        ):
            print(f"Skipping {addon}: not compiled")
            continue
        requirements = tests.parent / "requirements.txt"
        if requirements.exists():
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", str(requirements)],
                check=False,
            )
        print(f"::group::pytest {addon}", flush=True)
        returncode = subprocess.run(
            [sys.executable, "-m", "pytest", "-v", "--color=yes", "-ra"]
            + PYTEST_ARGS.get(addon, [])
            + [str(tests)],
            env=env,
            cwd=source,
            check=False,
        ).returncode
        print("::endgroup::", flush=True)
        # 5 means no tests were collected
        if returncode not in {0, 5}:
            failed.append(addon)

    if failed:
        print("Tests failed for:", ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
