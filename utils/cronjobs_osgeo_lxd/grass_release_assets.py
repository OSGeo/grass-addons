#!/usr/bin/env python3

############################################################################
#
# TOOL:         grass_release_assets.py
# AUTHOR(s):    Vaclav Petras
# PURPOSE:      List the source code files of published GRASS releases
# COPYRIGHT:    (c) 2026 Vaclav Petras and the GRASS Development Team
#
# SPDX-License-Identifier: GPL-2.0-or-later
#
#############################################################################

"""Print the source code files of the published GRASS releases

The release workflow of the grass repository (.github/workflows/
create_release_draft.yml) attaches the source code tarball with its MD5
and SHA256 checksum files and the ChangeLog to the GitHub release of each
tag. The release is published by the release manager.

For each published release (not a draft) tagged X.Y.Z or X.Y.ZRCn and
published on or after the cut-off date, one line is printed with the
version, the series (X.Y), the kind (final or rc), and the URLs of the
tarball (grass-<version>.tar.gz), its SHA256 and MD5 checksum files
(grass-<version>.tar.gz.sha256 and .md5), and the ChangeLog (ChangeLog.gz),
separated by tabs. The lines are sorted from the oldest to the newest
version. Releases and files which were not created by the CI, e.g. by hand,
are ignored, and so is a release with any of the files missing. Only the
Python standard library and no GitHub token is needed.

Called from fetch_release_source.sh.
"""

import argparse
import datetime
import http.client
import json
import re
import sys
import urllib.error
import urllib.request

# The newest releases come first. A job running every few hours needs only
# the newest few, and the full page of 30 releases is a response of 1 MB.
API_URL = "https://api.github.com/repos/OSGeo/grass/releases?per_page=10"
# Releases published before this date are not considered, so that the first
# run does not deploy the history. The releases up to 8.6.0 were uploaded
# to the server by hand. 8.6.0 (published 2026-12-16) is after the date,
# but the job leaves it as it is because its tarball is already there.
SINCE = "2026-12-01"
# The account the CI creates the releases and uploads the files with.
CI_ACCOUNT = "github-actions[bot]"
# The version becomes a part of a path and of file names on the server.
VERSION = re.compile(
    r"(?P<major>[0-9]+)\.(?P<minor>[0-9]+)\.(?P<micro>[0-9]+)(?:RC(?P<rc>[0-9]+))?"
)


def created_by_ci(item, key):
    """Return True if the release or file was created by the CI

    Anything else is reported and left out, so that a release created or
    a file uploaded by hand by mistake is not deployed.
    """
    login = (item.get(key) or {}).get("login")
    if login == CI_ACCOUNT:
        return True
    name = item.get("tag_name") or item.get("name")
    print(f"Ignoring {name} created by {login}, not by {CI_ACCOUNT}", file=sys.stderr)
    return False


def version_key(match):
    """Return a sort key for a version which puts RCs before the release"""
    rc = int(match["rc"]) if match["rc"] is not None else float("inf")
    return (int(match["major"]), int(match["minor"]), int(match["micro"]), rc)


def release_files(releases, since):
    """Return (version, series, kind, URLs...) for each usable release"""
    files = []
    for release in releases:
        tag = release["tag_name"]
        match = VERSION.fullmatch(tag)
        if not match or release["draft"] or not release.get("published_at"):
            continue
        published = datetime.date.fromisoformat(release["published_at"][:10])
        if published < since:
            continue
        if not created_by_ci(release, "author"):
            continue
        urls = {
            asset["name"]: asset["browser_download_url"]
            for asset in release["assets"]
            if asset.get("state", "uploaded") == "uploaded"
            and created_by_ci(asset, "uploader")
        }
        tarball = f"grass-{tag}.tar.gz"
        names = [tarball, f"{tarball}.sha256", f"{tarball}.md5", "ChangeLog.gz"]
        missing = [name for name in names if name not in urls]
        if missing:
            print(
                f"Ignoring {tag} which has no {', '.join(missing)}"
                f" uploaded by {CI_ACCOUNT}",
                file=sys.stderr,
            )
            continue
        series = f"{match['major']}.{match['minor']}"
        kind = "rc" if match["rc"] is not None else "final"
        files.append(
            (version_key(match), (tag, series, kind, *(urls[name] for name in names)))
        )
    return [line for unused, line in sorted(files)]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--api-url", default=API_URL, help="URL of the list of releases (for testing)"
    )
    parser.add_argument(
        "--since",
        default=SINCE,
        type=datetime.date.fromisoformat,
        help=f"ignore releases published before this date (default: {SINCE})",
    )
    args = parser.parse_args()

    request = urllib.request.Request(
        args.api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "grass-addons-cronjob",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            releases = json.load(response)
    except (
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        ValueError,
    ) as error:
        sys.exit(f"ERROR: Cannot get the list of releases: {error}")

    # No release since the cut-off date is a normal state, so nothing is
    # printed and the caller does nothing.
    for line in release_files(releases, args.since):
        print("\t".join(line))


if __name__ == "__main__":
    main()
