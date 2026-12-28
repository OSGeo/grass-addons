"""Tests for m.csv.clean."""

import os

import pytest

import grass.script as gs
from grass.exceptions import CalledModuleError
from grass.tools import Tools


@pytest.fixture
def clean(tmp_path):
    """Function which runs m.csv.clean on CSV text and returns the cleaned text"""
    project = tmp_path / "project"
    gs.create_project(project)
    input_file = tmp_path / "input.csv"
    output_file = tmp_path / "output.csv"
    with gs.setup.init(project, env=os.environ.copy()) as session:
        tools = Tools(session=session)

        def run(text, **parameters):
            input_file.write_text(text)
            tools.m_csv_clean(
                input=str(input_file), output=str(output_file), **parameters
            )
            return output_file.read_text()

        yield run


def test_default_cleaning(clean):
    """Column names are SQL compliant, whitespace is reduced, empty rows removed"""
    result = clean("id,site name,2021\n1,  a   b ,5\n,,\n")
    assert result == "id,site_name,col_2021\n1,a b,5\n"


def test_dates_in_header(clean):
    """Dates in any of the recognized formats are reformatted, other names kept"""
    result = clean("id,7/30/2021,8/1/21\n1,2,3\n", recognized_date="%m/%d/%Y,%m/%d/%y")
    assert result == "id,date_2021_07_30,date_2021_08_01\n1,2,3\n"


def test_dates_in_body(clean):
    """Dates in cells are reformatted on request, other values are kept"""
    result = clean(
        "id,day\n1,7/30/2021\n2,8/1/21\n3,unknown\n",
        recognized_date="%m/%d/%Y,%m/%d/%y",
        clean_date="%Y-%m-%d",
        cell_clean="date_format",
    )
    assert result == "id,day\n1,2021-07-30\n2,2021-08-01\n3,unknown\n"


def test_more_unnamed_columns_than_missing_names(clean):
    """The last of the provided names is numbered when there are not enough names"""
    result = clean("id,,,,\n1,2,3,4,5\n", missing_names="first,second")
    assert result == "id,first,second,second_2,second_3\n1,2,3,4,5\n"


def test_invalid_prefix(clean):
    """Prefix not starting with a letter is reported in the error message"""
    with pytest.raises(CalledModuleError, match="now <1_>"):
        clean("id\n1\n", prefix="1_")
