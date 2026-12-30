# Cronjobs OSGeo LXD

## Version overview

| **label**      | **version meaning**                                        |
| -------------- | ---------------------------------------------------------- |
| legacy         | legacy stable version, no longer recommended               |
| old            | old stable version, still in use, no longer recommended    |
| current stable | current stable version (recommended)                       |
| preview        | devel. version, for developers and new feature enthusiasts |

The name of the cronjob files reflects the GRASS GIS version being
compiled/packaged. The actual version numbers are only coded in the scripts
themselves.

## What's this?

This directory contains the relevant files to generate and deploy the GRASS GIS
Web pages (Hugo based, <https://grass.osgeo.org/>). Furthermore, source code and
binary snapshots are generated as well as all manual pages and the GRASS GIS
programmer's manual.

- cronjob schedule:
  - `cron_job_list_grass`
  - IMPORTANT: to activate any cronjob change, run the following on `grasslxd`
    container (as user `neteler`):
    - `crontab $HOME/cronjobs/cron_job_list_grass && crontab -l`
- deploy the GRASS GIS Web pages at <https://grass.osgeo.org/>:
  - `hugo_clean_and_update_job.sh`
  - The website is built by GitHub Actions in the
    [grass-website](https://github.com/OSGeo/grass-website) repo
    (`.github/workflows/build-production-site.yml`) on every push to `master`
    and published as a checksummed tarball on a per-deploy GitHub release, the
    newest of which is marked
    [`latest`](https://github.com/OSGeo/grass-website/releases/latest).
    This job downloads the tarball from the `latest` release, verifies its
    SHA256 checksum, and rsyncs it into `/var/www/html/`. It only needs `curl`,
    `tar`, `sha256sum`, and `rsync`; no Hugo, Node.js, or Dart Sass on the
    server, and no GitHub token (public release URL over HTTPS). To roll back a
    bad build, mark an older release as latest (`gh release edit <tag>
    --latest`) and this job deploys it on its next run. The formerly used
    `~/grass-website` checkout and the go-installed `hugo` binary are no longer
    needed.
- GRASS GIS source code weekly snapshots:
  - `cron_grass_legacy_src_snapshot.sh`
  - `cron_grass_old_src_snapshot.sh`
  - `cron_grass_current_stable_src_snapshot.sh`
  - `cron_grass_preview_src_snapshot.sh`
- GRASS GIS Linux binary weekly snapshots:
  - `cron_grass_legacy_build_binaries.sh`
  - `cron_grass_old_build_binaries.sh` (disabled)
  - `cron_grass_current_stable_build_binaries.sh`
  - `cron_grass_preview_build_binaries.sh`
- GRASS GIS addons manual pages:
  - addon manual pages are generated within above Linux binary weekly snapshots
- GRASS GIS 8 addons overview page at <https://grass.osgeo.org/grass8/manuals/addons/>:
  - `compile_addons_git.sh` - called from `cron_grass_XXX_build_binaries.sh`
  - `build-xml.py` - called from `cron_grass_XXX_build_binaries.sh`
    generates the modules.xml file required for the g.extension module
  - `grass-addons-index.sh` - called from `cron_grass_XXX_build_binaries.sh`
  - `get_page_description.py` - called from `grass-addons-index.sh`
- GRASS addons compiled for Windows, used by `g.extension` on Windows:
  - `fetch_unpack_windows_addons.sh`
  - `windows_addons_latest.py` - called from `fetch_unpack_windows_addons.sh`
  - The addons are compiled by GitHub Actions in this repository
    (`.github/workflows/ci-windows.yml`) for each supported GRASS version and
    published every night as one checksummed ZIP file per GRASS version on a
    [pre-release](https://github.com/OSGeo/grass-addons/releases).
    The name of a ZIP file ends with the platform the addons are compiled
    for (distribution and CPU architecture, e.g. `osgeo4w-x86_64`).
    This job takes the newest ZIP file for each platform and GRASS version,
    verifies its SHA256 checksum, and rsyncs its content into
    `/var/www/code_and_data/addons/grassX/binaries/<platform>/X.Y.Z/`,
    where `g.extension` of GRASS 8.5.1 and newer downloads them from. The
    build logs are in the `logs` subdirectory and the versions used for the
    build in `build-info.txt`. The list of addons (`modules.xml`, generated
    by the build on Linux into `addons/grassX/`) is copied next to the
    addons of each version, which is where `g.extension` reads it from on an
    alternative addon server. The platforms and GRASS versions come from the
    names of the published files, so the job needs no change for a new GRASS
    version or platform. It only needs `python3`, `curl`, `sha256sum`,
    `unzip`, `rsync`, and `flock`, and no GitHub token. Only pre-releases
    and files created by the CI (`github-actions[bot]`) are used; a
    pre-release created by hand is ignored. To roll back a bad build, delete
    its pre-release and this job deploys the previous one on its next run.
- GRASS release source code at <https://grass.osgeo.org/grassXY/source/>:
  - `fetch_release_source.sh`
  - `grass_release_assets.py` - called from `fetch_release_source.sh`
  - The release workflow of the [grass](https://github.com/OSGeo/grass)
    repository attaches the source code tarball with its MD5 and SHA256
    checksum files and the ChangeLog to the
    [GitHub release](https://github.com/OSGeo/grass/releases) of each tag.
    For each published release (`X.Y.Z` or `X.Y.ZRCn`), this job puts into
    `/var/www/code_and_data/grassXY/source/` the files which the release
    procedure (`doc/howto_release.md` in the grass repository, "Upload to
    OSGeo servers") used to upload by hand: `grass-VERSION.tar.gz` with
    `.tar.gz.md5` and `.tar.gz.sha256`, `grass-VERSION.md5sum`,
    `ChangeLog_VERSION.gz`, and `AUTHORS`, `COPYING`, `INSTALL.md`,
    `REQUIREMENTS.md`, and `CONTRIBUTING.md` taken from the tarball. For
    final releases (not RCs), `grass-X.Y-latest.tar.gz` and
    `grass-X.Y-latest.md5sum` link to the newest final release of the
    series. The tarball is verified with both checksum files before anything
    is written. Files which are already in the directory are never replaced,
    so the published files do not change and most runs do nothing. Missing
    files of a partially uploaded release are added, unless its tarball
    differs from the one in the GitHub release, which is reported as an error.
    The latest links never move to an older release.
    Only releases published on or after the cut-off date in
    `grass_release_assets.py` are considered (8.6.0 and older were uploaded
    by hand). It only needs `python3`, `curl`, `sha256sum`, `md5sum`, `tar`,
    and `flock`, and no GitHub token. Only releases and files created by the
    CI (`github-actions[bot]`) are used.
  - The release procedure uploads the same files to `download.osgeo.org`
    (`osgeo7-download`, `/osgeo/download/grass/grassXY/source/`), which has
    the same layout, so the job can run there with
    `TARGET_ROOT=/osgeo/download/grass`. Whether a cron job can run on that
    server, and as which user, is not known yet; until then, these files
    are still uploaded there by hand.
- GRASS GIS programmer's manual:
  - within `cron_grass_XXX_build_binaries.sh`
- compilation addons:
  - `compile_addons_git.sh` it's called with `$5` arg, addon is
    installed into own individual directory, with **bin/ docs/ etc/ scripts/**
    subdir e.g. db.join addon dir `$HOME/.grass8/addons/db.join/`, instead of
    directory structure`$HOME/.grass8/addons/` where **bin/ docs/ etc/ scripts/**
    subdir are shared across all installed addons (this dir structure is used
    to install the addon using the `g.extension` module). Addon installed directory
    is set via global variable [`GRASS_ADDON_BASE`](https://github.com/OSGeo/grass-addons/pull/656/commits/8c08184415ec32fe409bf09b2599b0506d7650ab#diff-f0fc8363c0e166fdbe9eecb74a9e261498ec0bbf15500e56b1bb1b5ba7afb900L119),
    e.g. for db.join addon is`GRASS_ADDON_BASE=$HOME/.grass8/addons/db.join/`.
    Before compilation and installation is downloaded [addons_paths.json](https://github.com/OSGeo/grass-addons/pull/656/commits/8c08184415ec32fe409bf09b2599b0506d7650ab#diff-f0fc8363c0e166fdbe9eecb74a9e261498ec0bbf15500e56b1bb1b5ba7afb900R128)
    but only once, for first compiled addon, and then this file is moved to
    [one level directory up](https://github.com/OSGeo/grass-addons/pull/656/commits/8c08184415ec32fe409bf09b2599b0506d7650ab#diff-f0fc8363c0e166fdbe9eecb74a9e261498ec0bbf15500e56b1bb1b5ba7afb900R133)
    to sharing for all next compiled add-ons, to prevent download this file
    again in next addon compilation loop e.g. move
    `$HOME/.grass8/addons/db.join/addons_paths.json` -> `$HOME/.grass8/addons/addons_paths.json`.
    Next during addon compilation addon is called
    [mkhtml.py](https://github.com/OSGeo/grass/blob/main/utils/mkhtml.py)
    script (generate html manual page), `get_addon_path()` function, where is
    the parsed global variable `GRASS_ADDON_BASE` (base directory of installed
    addon), where is trying to find the **addons_paths.json** file and in
    [directory one level up](https://github.com/OSGeo/grass/pull/2054/commits/5a374101a825c451675d18b0d59e6ac99ee6cb02#diff-3e1684c5c5d40b273b6488a9b5a5558f556d2bcf2973ba5106b6125e01aa6959R314).
    When the add-on was found among the official add-ons, the source code
    and add-on history URL are set on the html man page, the entire man
    page is generated.

## Web site organisation

Important: there are two web related directories on the server. The content
of source code/data is blended via symlinks into the html directory which
is served as grass.osgeo.org:

- `/var/www/code_and_data/`: contains source code, sample data, etc.
- `/var/www/html/`: contains the hugo generated files. The relevant
  subdirectories of `/var/www/code_and_data/` are linked into `/var/www/html/`.

## Infrastructure

The server is hosted as LXD container on `osgeo10-grass`, see:
<https://wiki.osgeo.org/wiki/SAC_Service_Status#grass>

The container is only accessible via the related OSGeo ssh jumphost and
registered ssh pubkey.

## Cronjob execution

It is controlled via `cron_job_list_grass` on the server in:

```text
grasslxd:/home/neteler/cronjobs/
```

## Running the scripts in a Docker container

Using a standard Docker image, we will clone the required repositories
inside the Docker container, set it up and run the cronjob bash scripts.
This setup facilitates automated builds, snapshots and handling of multiple
GRASS GIS versions in a Dockerised environment for continuous integration
or release management.

```bash
# using ubuntu:22.04 as ubuntu-latest is still missing PDAL
docker run -it ubuntu:22.04 bash
```

Run the following within docker:

```bash
export DEBIAN_FRONTEND=noninteractive
export TZ=Etc/UTC
apt update -y && apt install git gettext python3-sphinx doxygen graphviz zip -y

USER=`id -u -n`
MAINDIR=/home/$USER
SOURCE=$MAINDIR/src/
mkdir -p $SOURCE $MAINDIR/cronjobs/

# GRASS GIS addons: get a shallow clone into docker container
cd $SOURCE
git clone --depth=1 --branch grass8 https://github.com/OSGeo/grass-addons.git grass8-addons
# add links to cronjob scripts
(cd $MAINDIR/cronjobs/ \
    && ln -s $SOURCE/grass8-addons/utils/cronjobs_osgeo_lxd/*.sh .)
(cd $MAINDIR/cronjobs/ \
    && ln -s $SOURCE/grass8-addons/utils/cronjobs_osgeo_lxd/*.py .)

# needed for script runs in docker, to avoid major path complexity in scripts
ln -s /home/root/src /root/src
ln -s $MAINDIR/cronjobs /root/cronjobs

# repo release branches: get a shallow clone into docker container
for REPO in releasebranch_7_8 releasebranch_8_6 ; do
 git clone -b $REPO --single-branch --depth=1 \
     https://github.com/OSGeo/grass.git $REPO
done

# repo main branch: get a shallow clone into docker container
BRANCH=main
git clone --single-branch --depth=1 https://github.com/OSGeo/grass.git $BRANCH

# install dependencies
apt install $(cat $SOURCE/$BRANCH/.github/workflows/apt.txt) -y

# define python3 = python
update-alternatives --install /usr/bin/python python /usr/bin/python3 1

cd $SOURCE/grass8-addons/utils/cronjobs_osgeo_lxd/

# run all cronjob scripts
bash cron_grass_current_stable_build_binaries.sh \
  && bash cron_grass_current_stable_src_snapshot.sh \
  && bash cron_grass_legacy_build_binaries.sh \
  && bash cron_grass_legacy_src_snapshot.sh \
  && bash cron_grass_old_build_binaries.sh \
  && bash cron_grass_preview_build_binaries.sh \
  && bash cron_grass_preview_src_snapshot.sh
```
