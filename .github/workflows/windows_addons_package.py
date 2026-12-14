############################################################################
#
# MODULE:    windows_addons_package.py
# AUTHOR(S): Vaclav Petras
# PURPOSE:   Package the addons compiled for Windows
#
# SPDX-FileCopyrightText: 2026 Vaclav Petras
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
#
#############################################################################

"""Package the addons compiled for Windows for publishing

Usage: windows_addons_package.py DIRECTORY KEY=VALUE...

DIRECTORY has one subdirectory per compiled addon with the tree g.extension
unpacks into the addon directory, and logs with one log per addon and
index.log, where each line ends with SUCCESS or FAILED. Each addon becomes
NAME.zip with NAME.md5sum, the logs become logs.zip, and the KEY=VALUE
pairs go to build-info.txt, which marks a complete build.

The exit code is 1 when no addon is compiled or more than MAX_FAILED
(environment variable, default 40) fail. Then only the logs directory is
left, so that the addons of a broken build are not published.
"""

import datetime
import hashlib
import os
import shutil
import sys
from pathlib import Path


def main():
    directory = Path(sys.argv[1])
    info = sys.argv[2:]
    max_failed = int(os.environ.get("MAX_FAILED", "40"))
    logs = directory / "logs"
    addons = sorted(
        path for path in directory.iterdir() if path.is_dir() and path != logs
    )

    lines = (logs / "index.log").read_text(encoding="utf-8").splitlines()
    failed = [
        line[: -len("FAILED")].strip() for line in lines if line.endswith("FAILED")
    ]
    built = sum(line.endswith("SUCCESS") for line in lines)
    print(f"{built} addons compiled, {len(failed)} failed to compile")
    for name in failed:
        print(f"  {name}")
    # A few addons do not compile on Windows, which is accepted. When many
    # fail or none is compiled, the build is taken as broken, so that its
    # addons are not published and the server keeps the previous ones.
    error = None
    if not built:
        error = "No addon was compiled"
    elif len(failed) > max_failed:
        error = (
            f"{len(failed)} addons failed to compile, at most {max_failed} are accepted"
        )
    if error:
        for addon in addons:
            shutil.rmtree(addon)
        sys.exit(f"::error::{error}")

    for addon in addons:
        # The batch files made by the Autotools build refer to GISBASE.
        for batch_file in addon.glob("bin/*.bat"):
            batch_file.write_bytes(
                b"".join(
                    line.replace(b"GISBASE", b"GRASS_ADDON_BASE", 1)
                    for line in batch_file.read_bytes().splitlines(keepends=True)
                )
            )
        # Left there by the build of some addons.
        shutil.rmtree(addon / "grass-addons", ignore_errors=True)
        archive = Path(shutil.make_archive(str(addon), "zip", addon))
        shutil.rmtree(addon)
        checksum = hashlib.md5(archive.read_bytes()).hexdigest()  # noqa: S324
        (directory / f"{addon.name}.md5sum").write_text(
            f"{checksum}  {archive.name}\n", encoding="utf-8"
        )
    # Keep the per-addon build logs as one archive next to the addons.
    shutil.make_archive(str(logs), "zip", directory, "logs")
    shutil.rmtree(logs)

    now = datetime.datetime.now(datetime.timezone.utc)
    info += [
        f"addons_commit={os.environ.get('GITHUB_SHA', '')}",
        f"build_date={now.strftime('%Y-%m-%dT%H:%M:%SZ')}",
    ]
    (directory / "build-info.txt").write_text("\n".join(info) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
