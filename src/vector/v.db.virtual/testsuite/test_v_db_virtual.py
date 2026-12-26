#!/usr/bin/env python3
# AUTHOR(S):    程梓粤 (Cheng Ziyue)
#               赣南师范大学地理与环境规划学院 (College of Geography and Environmental Planning, Gannan Normal University)
#               指导教师：王德辉 (Wang Dehui)，副教授
#
# ACKNOWLEDGMENTS:
#               The author gratefully acknowledges Associate Professor Dehui
#               Wang of Gannan Normal University for his guidance and support
#               throughout this work.
"""Tests for v.db.virtual using the North Carolina sample dataset."""

import csv
import io
import json
import unittest
from pathlib import Path

import grass.script as gs
from grass.exceptions import CalledModuleError
from grass.gunittest.case import TestCase
from grass.gunittest.gmodules import SimpleModule
from grass.gunittest.main import test


class TestVirtualSqlLayer(TestCase):
    """Test cross-layer virtual SQL queries and vector materialization."""

    join_query = (
        "SELECT DISTINCT h.cat AS cat, h.NAME AS HOSPITAL, "
        "z.NAME AS ZIP_NAME FROM h JOIN z "
        "ON CAST(h.ZIP AS INTEGER) = CAST(z.ZIPNUM AS INTEGER)"
    )
    output_map = "vdbv_test_out"
    keep_map = "vdbv_test_keep"
    definition = "vdbv_test_layer"

    @classmethod
    def setUpClass(cls):
        """Check that the required NC sample maps are available."""
        present = set(gs.list_grouped(type="vector").get(gs.gisenv()["MAPSET"], []))
        required = {"hospitals", "zipcodes_wake", "schools_wake", "firestations"}
        if not required.issubset(present):
            raise unittest.SkipTest("NC sample vector maps are not available")
        cls.maps_to_remove = [cls.output_map, cls.keep_map]

    @classmethod
    def tearDownClass(cls):
        """Remove temporary maps and saved query definitions."""
        gisenv = gs.gisenv()
        definition_file = (
            Path(gisenv["GISDBASE"])
            / gisenv["LOCATION_NAME"]
            / gisenv["MAPSET"]
            / ".vdbvirtual"
            / (cls.definition + ".json")
        )
        if definition_file.exists():
            definition_file.unlink()
        gs.run_command(
            "g.remove",
            type="vector",
            name=cls.maps_to_remove,
            flags="f",
            quiet=True,
        )

    def test_single_table_query(self):
        """Query a single vector attribute table as JSON."""
        out = gs.read_command(
            "v.db.virtual",
            input="hospitals",
            query="SELECT cat, NAME, ZIP FROM hospitals ORDER BY cat",
            format="json",
        )
        rows = json.loads(out)
        self.assertEqual(len(rows), 160)
        self.assertEqual(rows[0]["NAME"], "Cherry Hospital")

    def test_cross_map_join(self):
        """Join hospitals with ZIP code areas using explicit aliases."""
        out = gs.read_command(
            "v.db.virtual",
            input="hospitals,zipcodes_wake",
            alias="h,z",
            query=self.join_query,
            format="csv",
        )
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual(len(rows), 7)
        self.assertEqual(rows[0]["ZIP_NAME"], "RALEIGH")

    def test_cte_aggregation(self):
        """Aggregate school counts by ZIP code with a CTE and LEFT JOIN."""
        out = gs.read_command(
            "v.db.virtual",
            input="schools_wake,zipcodes_wake",
            alias="sch,z",
            query=(
                "WITH cnt AS (SELECT ADDRZIPCOD, COUNT(*) AS n "
                "FROM sch GROUP BY ADDRZIPCOD) "
                "SELECT DISTINCT z.ZIPCODE, COALESCE(cnt.n, 0) AS n FROM z "
                "LEFT JOIN cnt ON substr(z.ZIPCODE, -5) = cnt.ADDRZIPCOD "
                "ORDER BY n DESC"
            ),
            format="json",
        )
        rows = json.loads(out)
        self.assertEqual(rows[0]["n"], 17)
        self.assertEqual(rows[0]["ZIPCODE"], "RALEIGH 27610")

    def test_csv_output_with_limit(self):
        """Limit the number of returned CSV rows."""
        out = gs.read_command(
            "v.db.virtual",
            input="firestations",
            query="SELECT cat, LABEL, CITY FROM firestations ORDER BY cat",
            format="csv",
            limit=3,
        )
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["LABEL"], "Morrisville #3")

    def test_vector_materialization(self):
        """Materialize joined attributes into a new GRASS vector map."""
        gs.run_command(
            "v.db.virtual",
            input="hospitals,zipcodes_wake",
            alias="h,z",
            query=self.join_query,
            geometry="hospitals",
            output=self.output_map,
            overwrite=True,
        )
        self.assertVectorExists(self.output_map)
        info = gs.vector_info(self.output_map)
        self.assertEqual(info["points"], 7)
        columns = gs.vector_columns(self.output_map)
        self.assertIn("HOSPITAL", columns)
        self.assertIn("ZIP_NAME", columns)
        rows = gs.read_command("v.db.select", map=self.output_map).strip().splitlines()
        self.assertEqual(len(rows), 8)

    def test_keep_all_geometries(self):
        """Keep all source geometries even when the query returns fewer rows."""
        gs.run_command(
            "v.db.virtual",
            input="hospitals,zipcodes_wake",
            alias="h,z",
            query=(
                "SELECT DISTINCT h.cat AS cat, h.NAME AS HOSPITAL FROM h "
                "JOIN z ON CAST(h.ZIP AS INTEGER) = CAST(z.ZIPNUM AS INTEGER)"
            ),
            geometry="hospitals",
            output=self.keep_map,
            flags="k",
            overwrite=True,
        )
        self.assertVectorExists(self.keep_map)
        info = gs.vector_info(self.keep_map)
        self.assertEqual(info["points"], 160)

    def test_save_list_and_reuse(self):
        """Save a named definition, list it, and execute it again."""
        gs.run_command(
            "v.db.virtual",
            input="hospitals,zipcodes_wake",
            alias="h,z",
            query=(
                "SELECT DISTINCT h.cat AS cat, h.NAME FROM h JOIN z "
                "ON CAST(h.ZIP AS INTEGER) = CAST(z.ZIPNUM AS INTEGER)"
            ),
            save=self.definition,
        )
        module = SimpleModule("v.db.virtual", flags="l")
        self.assertModule(module)
        self.assertIn(self.definition, module.outputs.stderr)
        out = gs.read_command("v.db.virtual", name=self.definition, format="csv")
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual(len(rows), 7)

    def test_sqlfile_with_comments(self):
        """Read a SQL query from a file that starts with comment lines."""
        sqlfile = Path(__file__).parent / "data" / "sample_query.sql"
        out = gs.read_command(
            "v.db.virtual",
            input="hospitals,zipcodes_wake",
            alias="h,z",
            sqlfile=str(sqlfile),
            format="csv",
        )
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual(len(rows), 7)

    def test_readonly_guard(self):
        """Block write SQL and leave the source attribute table intact."""
        for query in ("DROP TABLE hospitals", "DELETE FROM hospitals"):
            with self.assertRaises(CalledModuleError):
                gs.read_command("v.db.virtual", input="hospitals", query=query)
        rows = gs.read_command("v.db.select", map="hospitals").strip().splitlines()
        self.assertEqual(len(rows), 161)

    def test_error_handling(self):
        """Report missing cat column and missing input maps clearly."""
        module = SimpleModule(
            "v.db.virtual",
            input="hospitals",
            query="SELECT NAME FROM hospitals",
            output="vdbv_test_invalid",
        )
        self.assertModuleFail(module)
        self.assertIn("cat", module.outputs.stderr)
        module = SimpleModule(
            "v.db.virtual",
            input="nonexistent_map",
            query="SELECT 1",
        )
        self.assertModuleFail(module)
        self.assertIn("not found", module.outputs.stderr)


if __name__ == "__main__":
    test()
