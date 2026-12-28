##############################################################################
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
##############################################################################
"""In-memory GRASS runtime shim for end-to-end i.rsprep.suite tests."""

import importlib.machinery
import importlib.util
import os
import sys
import types

import numpy as np

from raster_io import open_raster, origin_transform, write_tif

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPTS = ROOT
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)


class FakeGrass:
    RASTERS = {}
    OPTIONS = {}
    FLAGS = {}
    MESSAGES = []

    @staticmethod
    def parser():
        return FakeGrass.OPTIONS, FakeGrass.FLAGS

    @staticmethod
    def message(msg):
        FakeGrass.MESSAGES.append(str(msg))

    @staticmethod
    def warning(msg):
        FakeGrass.MESSAGES.append("WARN: " + str(msg))

    @staticmethod
    def fatal(msg):
        raise RuntimeError("GRASS fatal: " + str(msg))

    @staticmethod
    def parse_command(_prog, _flags=None):
        return {"rows": "40", "cols": "40", "nsres": "30", "ewres": "30"}

    @staticmethod
    def run_command(prog, **kwargs):
        if prog.startswith("i.rsprep.") or prog.startswith("i.physac."):
            opts = {k: v for k, v in kwargs.items() if k != "flags"}
            fl = kwargs.get("flags", "")
            fdict = dict.fromkeys(fl, True) if isinstance(fl, str) else (fl or {})
            call_addon(prog, opts, fdict)
        elif prog == "r.out.gdal":
            names = [v.strip() for v in kwargs["input"].split(",")]
            arrays = [FakeGrass.RASTERS[n] for n in names]
            data = np.stack(arrays, axis=-1).astype(np.float32)
            write_tif(
                kwargs["output"],
                np.moveaxis(data, -1, 0),
                origin=(0.0, 1200.0),
                res=30.0,
                crs="EPSG:32633",
            )
        elif prog == "r.in.gdal":
            with open_raster(kwargs["input"]) as src:
                if "band" in kwargs:
                    arr = src.read(int(kwargs["band"])).astype(np.float32)
                    FakeGrass.RASTERS[kwargs["output"]] = arr
                else:
                    for b in range(1, src.count + 1):
                        name = (
                            kwargs["output"]
                            if src.count == 1
                            else "{}.{}".format(kwargs["output"], b)
                        )
                        FakeGrass.RASTERS[name] = src.read(b).astype(np.float32)
        elif prog == "g.rename":
            pairs = [x.strip() for x in str(kwargs["raster"]).split(",")]
            for i in range(0, len(pairs) - 1, 2):
                if pairs[i] in FakeGrass.RASTERS:
                    FakeGrass.RASTERS[pairs[i + 1]] = FakeGrass.RASTERS.pop(pairs[i])
        elif prog in ("r.support", "g.region"):
            pass
        else:
            raise NotImplementedError("Mock does not implement " + prog)


def install_fake_grass():
    grass_mod = types.ModuleType("grass")
    gs_mod = types.ModuleType("grass.script")
    for name in (
        "parser",
        "message",
        "warning",
        "fatal",
        "parse_command",
        "run_command",
    ):
        setattr(gs_mod, name, getattr(FakeGrass, name))
    grass_mod.script = gs_mod
    sys.modules["grass"] = grass_mod
    sys.modules["grass.script"] = gs_mod
    FakeGrass.RASTERS.clear()
    FakeGrass.MESSAGES.clear()
    if "physac_gio" in sys.modules:
        del sys.modules["physac_gio"]
    return grass_mod


def uninstall_fake_grass():
    sys.modules.pop("grass", None)
    sys.modules.pop("grass.script", None)


def load_addon(name):
    path = os.path.join(SCRIPTS, name)
    if not os.path.isfile(path):
        path += ".py"
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def _declared_defaults(name):
    defaults = {}
    key = None
    path = os.path.join(SCRIPTS, name)
    if not os.path.isfile(path):
        path += ".py"
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line.startswith("# %option") or line.startswith("# %flag"):
                key = None
            elif line.startswith("# % key:"):
                key = line.split(":", 1)[1].strip()
            elif line.startswith("# % answer:") and key:
                defaults[key] = line.split(":", 1)[1].strip()
    return defaults


def call_addon(name, options, flags=None):
    defaults = _declared_defaults(name)
    defaults.update(
        {
            k: (",".join(str(x) for x in v) if isinstance(v, (list, tuple)) else str(v))
            for k, v in options.items()
        }
    )
    FakeGrass.OPTIONS = defaults
    FakeGrass.FLAGS = flags or {}
    load_addon(name).main()
