#!/bin/bash

############################################################################
#
# TOOL:         fetch_release_source.sh
# AUTHOR(s):    Vaclav Petras
# PURPOSE:      Deploy the source code of GRASS releases from GitHub
# COPYRIGHT:    (c) 2026 Vaclav Petras and the GRASS Development Team
#
# SPDX-License-Identifier: GPL-2.0-or-later
#
#############################################################################

# The release workflow of the grass repository attaches the source code
# tarball with its checksum files and the ChangeLog to the GitHub release of
# each tag:
#   https://github.com/OSGeo/grass/releases
#
# This job puts the files of each published release (X.Y.Z or X.Y.ZRCn)
# into the source code directory of its series, e.g. for 8.6.0:
#   $TARGET_ROOT/grass86/source/
# as the procedure "Upload to OSGeo servers" in doc/howto_release.md of the
# grass repository does by hand. The files are:
#   grass-VERSION.tar.gz, grass-VERSION.tar.gz.md5, grass-VERSION.tar.gz.sha256
#   grass-VERSION.md5sum (md5sum of the tarball)
#   ChangeLog_VERSION.gz (ChangeLog.gz of the release)
#   AUTHORS, COPYING, INSTALL.md, REQUIREMENTS.md, CONTRIBUTING.md (taken
#     from the tarball, shared by all releases of the series, so the newest
#     deployed release wins)
# For final releases (not RCs), the links grass-X.Y-latest.tar.gz and
# grass-X.Y-latest.md5sum point to the files of the newest final release of
# the series.
#
# The same layout is used on download.osgeo.org, so the job can run there
# with TARGET_ROOT=/osgeo/download/grass.
#
# Only releases published on or after the cut-off date in
# grass_release_assets.py are considered (override with
# LOOKUP_ARGS="--since YYYY-MM-DD").
#
# It requires python3, curl, sha256sum, md5sum, tar and flock. No GitHub
# token is needed (public API and release URLs over HTTPS).
####
# Procedure, for each release:
#  1. skip it if all its files are already in the target directory
#  2. download the files and verify the tarball with the SHA256 and MD5
#     checksum files of the release
#  3. take the shared files from the tarball and compute the md5sum file
#  4. copy the files to the target directory, the tarball last
# Files of a release which are already there are never replaced, so the
# published files do not change. When only some of them are there, e.g. after
# an interrupted upload by hand, the missing ones are added, but only if the
# tarball there is the one from the release. The target directory is not
# touched when any of the steps 1-3 fails. When step 4 fails, the next run
# adds the rest.
# After that, the latest links of each series are updated. A link which points
# to a newer release, e.g. one uploaded by hand, is left as it is.
####

# Overridable for testing (e.g. TARGET_ROOT=/tmp/www LOOKUP_ARGS="--api-url ...")
LOOKUP="${LOOKUP:-$(dirname "$(readlink -f "$0")")/grass_release_assets.py}"
LOOKUP_ARGS="${LOOKUP_ARGS:-}"
WORK="${WORK:-${HOME}/grass-release-source-deploy}"
TARGET_ROOT="${TARGET_ROOT:-/var/www/code_and_data}"

# Files taken from the tarball, shared by all releases of a series.
SHARED_FILES="AUTHORS COPYING INSTALL.md REQUIREMENTS.md CONTRIBUTING.md"

# download a file, giving up on a stalled connection so that runs do not pile up
download () {
  curl -fsSL --connect-timeout 30 --max-time 900 -o "$1" "$2"
}

# 8.6 -> grass86/source
target_dir () {
  echo "$TARGET_ROOT/grass${1%%.*}${1#*.}/source"
}

# Copy a file into a directory under a temporary name and rename it, so that
# a download never sees a partially written file and so that a file created
# by another user of this account (which cp could not overwrite) is replaced
# as well. The temporary name starts with a dot, so the web server does not
# list it. Times are kept as scp -p in the manual procedure does.
install_file () {
  cp -p "$1" "$2/.$3.part" && mv -f "$2/.$3.part" "$2/$3"
}

# Print the files of a release which are not in the target directory. The
# tarball is the last one.
missing_files () {
  for file in "grass-$1.tar.gz.sha256" "grass-$1.tar.gz.md5" \
      "grass-$1.md5sum" "ChangeLog_$1.gz" "grass-$1.tar.gz" ; do
    [ -e "$2/$file" ] || echo "$file"
  done
}

deploy () {
  version=$1
  series=$2
  tarball_url=$3
  sha256_url=$4
  md5_url=$5
  changelog_url=$6

  target=$(target_dir "$series")
  tarball="grass-${version}.tar.gz"

  missing=$(missing_files "$version" "$target")
  if [ -z "$missing" ] ; then
    echo "GRASS $version is already deployed."
    return 0
  fi

  echo "Deploying GRASS $version to <$target>..."
  staging="staging-${version}"
  rm -rf "$staging"
  mkdir "$staging" || return 1
  (
    cd "$staging" || exit 1
    download "$tarball" "$tarball_url" || exit 1
    download "$tarball.sha256" "$sha256_url" || exit 1
    download "$tarball.md5" "$md5_url" || exit 1
    download "ChangeLog_${version}.gz" "$changelog_url" || exit 1
    # check the tarball whatever file name the checksum files have in them
    echo "$(cut -d ' ' -f 1 "$tarball.sha256")  $tarball" | sha256sum -c - || exit 1
    echo "$(cut -d ' ' -f 1 "$tarball.md5")  $tarball" | md5sum -c - || exit 1
    md5sum "$tarball" > "grass-${version}.md5sum" || exit 1
    mkdir shared || exit 1
    for file in $SHARED_FILES ; do
      if ! tar -xzf "$tarball" -C shared --strip-components=1 \
          "grass-${version}/$file" ; then
        echo "WARNING: No $file in $tarball, keeping the deployed one."
      fi
    done
  ) || return 1

  new_tarball=1
  if [ -e "$target/$tarball" ] ; then
    new_tarball=0
    if ! cmp -s "$staging/$tarball" "$target/$tarball" ; then
      echo "ERROR: <$target/$tarball> differs from the release, check it by hand."
      return 1
    fi
  fi

  mkdir -p "$target" || return 1
  for file in "$staging"/shared/* ; do
    # When only completing a release, the shared files which are there can be
    # from a newer one.
    if [ -f "$file" ] && \
        { [ "$new_tarball" -eq 1 ] || [ ! -e "$target/${file##*/}" ] ; } ; then
      install_file "$file" "$target" "${file##*/}" || return 1
    fi
  done
  # The tarball goes last, so that it is not there without its checksums.
  for file in $missing ; do
    install_file "$staging/$file" "$target" "$file" || return 1
  done

  rm -rf "$staging"
  return 0
}

# Point a link to a file, replacing the link by renaming as install_file does.
set_link () {
  directory=$1
  link=$2
  file=$3
  if [ "$(readlink "$directory/$link")" = "$file" ] ; then
    return 0
  fi
  echo "Linking <$directory/$link> to <$file>"
  rm -f "$directory/.$link.part"
  ln -s "$file" "$directory/.$link.part" && \
    mv -fT "$directory/.$link.part" "$directory/$link"
}

# Link grass-X.Y-latest.* to the files of a deployed final release unless
# the tarball link already points to an existing newer one.
update_latest () {
  series=$1
  version=$2
  target=$(target_dir "$series")
  if [ ! -f "$target/grass-${version}.tar.gz" ] || \
      [ ! -f "$target/grass-${version}.md5sum" ] ; then
    return 0
  fi
  current=$(readlink "$target/grass-${series}-latest.tar.gz")
  if [ -n "$current" ] && [ -e "$target/$current" ] && \
      [ "$current" != "grass-${version}.tar.gz" ] && \
      [ "$(printf '%s\n' "$current" "grass-${version}.tar.gz" | \
        sort -V | tail -n 1)" = "$current" ] ; then
    echo "WARNING: Latest $series is <$current>, not linking older $version."
    return 0
  fi
  set_link "$target" "grass-${series}-latest.tar.gz" "grass-${version}.tar.gz" && \
    set_link "$target" "grass-${series}-latest.md5sum" "grass-${version}.md5sum"
}

# New files and directories are writable for the group and readable for all.
umask 002

mkdir -p "$WORK" || exit 1
cd "$WORK" || exit 1

# Two runs at the same time would use the same staging directory.
exec 9> lock
if ! flock -n 9 ; then
  echo "Another run is in progress."
  exit 0
fi

# shellcheck disable=SC2086 # the arguments are split on purpose
releases=$(python3 "$LOOKUP" $LOOKUP_ARGS) || exit 1

STATUS=0
CHECKED=0
DEPLOYED=0
declare -A LATEST
while IFS=$'\t' read -r version series kind tarball_url sha256_url md5_url changelog_url ; do
  [ -n "$version" ] || continue
  CHECKED=$((CHECKED + 1))
  target=$(target_dir "$series")
  was_deployed=0
  [ -z "$(missing_files "$version" "$target")" ] && was_deployed=1
  if ! deploy "$version" "$series" "$tarball_url" "$sha256_url" "$md5_url" "$changelog_url" ; then
    echo "ERROR: Deployment of GRASS $version failed."
    STATUS=1
    continue
  fi
  [ "$was_deployed" -eq 0 ] && DEPLOYED=$((DEPLOYED + 1))
  # The releases are sorted from the oldest, so the last one wins.
  if [ "$kind" = "final" ] ; then
    LATEST[$series]=$version
  fi
done <<< "$releases"

for series in "${!LATEST[@]}" ; do
  if ! update_latest "$series" "${LATEST[$series]}" ; then
    echo "ERROR: Linking the latest release of GRASS $series failed."
    STATUS=1
  fi
done

echo "Checked $CHECKED releases, deployed $DEPLOYED."
exit $STATUS
