"""Fixtures for the i.hyper.import product=envi tests."""

import os
from types import SimpleNamespace

import pytest

import grass.script as gs
from grass.experimental import TemporaryMapsetSession
from grass.tools import Tools

EPSG = 32631


@pytest.fixture(scope="module")
def module_session(tmp_path_factory):
    """UTM 31N project shared by the tests of this module."""
    project = tmp_path_factory.mktemp("i_hyper_import_envi") / "project"
    gs.create_project(project, epsg=str(EPSG))
    with gs.setup.init(project, env=os.environ.copy()) as session:
        yield session


@pytest.fixture
def envi(module_session, tmp_path):
    """Isolated mapset, Tools handle and a folder for the ENVI files."""
    with TemporaryMapsetSession(env=module_session.env) as session:
        with Tools(session=session) as tools:
            yield SimpleNamespace(tools=tools, env=session.env, folder=tmp_path)
