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
(environment variable) fail. Then only the logs directory is
left, so that the addons of a broken build are not published.
"""

import datetime
import hashlib
import os
import shutil
import stat
import sys
from pathlib import Path


def remove_tree(path):
    """Remove a directory also when it has read-only files

    Git marks its object files read-only, which stops their removal on
    Windows.
    """

    def remove_read_only(function, name, _):
        os.chmod(name, stat.S_IWRITE)
        function(name)

    shutil.rmtree(path, onexc=remove_read_only)


def main():
    directory = Path(sys.argv[1])
    info = sys.argv[2:]
    max_failed = int(os.environ["MAX_FAILED"])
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
            remove_tree(addon)
        print(f"::error::{error}")
        sys.exit(1)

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
        if (addon / "grass-addons").exists():
            remove_tree(addon / "grass-addons")
        archive = Path(shutil.make_archive(str(addon), "zip", addon))
        remove_tree(addon)
        checksum = hashlib.md5(archive.read_bytes(), usedforsecurity=False).hexdigest()
        # The text files are written with LF line endings, also on Windows,
        # because the publishing job reads build-info.txt on Linux.
        (directory / f"{addon.name}.md5sum").write_text(
            f"{checksum} *{archive.name}\n", encoding="utf-8", newline="\n"
        )
    # Keep the per-addon build logs as one archive next to the addons.
    shutil.make_archive(str(logs), "zip", directory, "logs")
    remove_tree(logs)

    now = datetime.datetime.now(datetime.timezone.utc)
    info += [
        f"addons_commit={os.environ.get('GITHUB_SHA', '')}",
        f"build_date={now.strftime('%Y-%m-%dT%H:%M:%SZ')}",
    ]
    (directory / "build-info.txt").write_text(
        "\n".join(info) + "\n", encoding="utf-8", newline="\n"
    )


if __name__ == "__main__":
    main()
