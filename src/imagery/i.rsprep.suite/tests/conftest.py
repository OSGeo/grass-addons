##############################################################################
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
##############################################################################
"""Shared pytest setup for the i.rsprep.suite add-on tests."""

import builtins
import os
import sys

# GRASS installs the gettext marker ``_`` into builtins at runtime; tests run
# outside a GRASS session need the same no-op marker.
if not hasattr(builtins, "_"):
    builtins._ = lambda text: text

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for path in (ROOT, os.path.join(ROOT, "tests")):
    if path not in sys.path:
        sys.path.insert(0, path)
