# v.db.virtual

## NAME

**v.db.virtual** - Defines and queries virtual SQL layers across GRASS
vector attribute tables.

## KEYWORDS

vector, attribute table, database, SQL, virtual layer

## SYNOPSIS

**v.db.virtual**
**v.db.virtual --help**
**v.db.virtual** [**input**=*name[,name,...]*]
[**alias**=*name[,name,...]*] [**query**=*string*]
[**sqlfile**=*name*] [**name**=*string*] [**save**=*string*]
[**output**=*name*] [**geometry**=*name*] [**layer**=*integer*]
[**format**=*plain|csv|json*] [**limit**=*integer*]
[**-k**] [**-l**] [**-v**]
[--**overwrite**] [--**help**] [--**verbose**] [--**quiet**] [--**ui**]

### Flags

- **-k**: Keep all geometries of the geometry map when creating output
  (unmatched attributes are NULL).
- **-l**: List saved virtual layer definitions.
- **-v**: Verbose output (print virtual table mapping and execution
  details).

### Parameters

- **input**=*name[,name,...]*: Comma-separated vector maps exposed as
  virtual SQL tables (`name[@mapset]`).
- **alias**=*name[,name,...]*: Comma-separated aliases corresponding to
  input maps; defaults to map names.
- **query**=*string*: SQL `SELECT` / `WITH` statement evaluated over the
  virtual tables.
- **sqlfile**=*name*: File containing the SQL query (alternative to
  `query=`).
- **name**=*string*: Name of a saved virtual layer definition to execute.
- **save**=*string*: Save the current virtual layer definition under this
  name.
- **output**=*name*: Materialize the query result as a GRASS vector map
  (requires a `cat` column in the result).
- **geometry**=*name*: Vector map providing geometry for the output map;
  defaults to the first input map.
- **layer**=*integer*: Layer number of input vector maps (default: `1`).
- **format**=*plain|csv|json*: Output format when no vector map is created
  (default: `plain`).
- **limit**=*integer*: Maximum number of rows to print, `0` means all rows
  (default: `0`).

## DESCRIPTION

*v.db.virtual* brings QGIS-style **Virtual Layers** to GRASS GIS. It
exposes the attribute tables of one or more existing vector maps as SQL
tables in an isolated in-memory SQLite database, evaluates a user-defined
read-only `SELECT` or `WITH` query over them, and either prints the result
or materializes it as a new GRASS vector map.

Typical use cases include cross-map `JOIN`, `UNION`, `GROUP BY`
aggregation, subqueries, common table expressions (CTE), window functions
and computed attributes without creating intermediate copies of the input
attribute tables.

The module works in three steps:

1. For each map in `input`, the connected attribute table is resolved with
   *v.db.connect* metadata. For SQLite-backed maps (the GRASS default) the
   mapset's SQLite database is attached and the table is copied into the
   in-memory virtual database under `alias`, preserving column names and
   types. For other drivers (e.g. DBF, PostgreSQL), attributes are read
   through *v.db.select* and loaded into equivalent temporary tables.
2. The user query is executed under an SQLite authorizer that permits only
   read operations (`SELECT`, `READ`, `FUNCTION`, `RECURSIVE`), so the
   original mapset attribute databases can never be modified.
3. If `output` is given, the result's `cat` column is matched against the
   categories of `geometry` (by default the first input map). *v.extract*
   selects the matching geometries, and *v.db.addtable* / *db.execute*
   create and populate the new attribute table. With flag `-k`, all
   geometries of the geometry map are kept and unmatched attributes are
   left NULL.

Saved virtual layer definitions are stored as small JSON files inside
`<MAPSET>/.vdbvirtual/` and can be re-run with `name=` or inspected with
`-l`.

## NOTES

- The SQL dialect is SQLite SQL. Table and column names are
  case-insensitive; aliases are normalized to valid SQL identifiers when
  necessary.
- To create a vector `output`, the query result **must** contain an
  integer column named `cat` (or aliased as `cat`), for example
  `SELECT a.cat AS cat, ...`. Duplicate `cat` values are deduplicated
  using the last row and a warning is issued for non-integer values.
- *v.db.virtual* only manipulates attribute tables and category matching;
  it does **not** add geometric constructors or topological operators, and
  it does not export maps to Web formats. Use *v.geom* for geometric
  operations and *m.webmap.export* for Web map publishing.
- The input maps are never modified. The output map is created in the
  current mapset; `--overwrite` replaces an existing output map.
- For large result sets, `limit=` only restricts console printing and does
  not affect the vector output.

## EXAMPLES

The following examples were verified against the North Carolina sample
dataset `nc_spm_08_grass7` (EPSG:3358), mapset `PERMANENT`.

### Single-table query

```bash
v.db.virtual input=hospitals \
  query="SELECT cat, NAME, ZIP, CITY FROM hospitals ORDER BY cat" limit=5
# 160 rows; first row: 1 | Cherry Hospital | 27533 | Goldsboro
```

### Cross-map JOIN with type conversion and virtual aliases

`hospitals.ZIP` is a character ZIP code while `zipcodes_wake.ZIPNUM` is
numeric, so the virtual SQL expression engine can join them directly:

```bash
v.db.virtual input=hospitals,zipcodes_wake alias=h,z \
  query="SELECT DISTINCT h.cat AS cat, h.NAME AS HOSPITAL, \
         h.ZIP, z.NAME AS ZIP_NAME, CAST(z.ZIPNUM AS INTEGER) AS ZIPNUM \
         FROM h JOIN z ON CAST(h.ZIP AS INTEGER) = CAST(z.ZIPNUM AS INTEGER) \
         ORDER BY h.cat"
# 7 matched hospital-ZIP pairs
```

### Aggregation with a common table expression

```bash
v.db.virtual input=schools_wake,zipcodes_wake alias=sch,z \
  query="WITH cnt AS (SELECT ADDRZIPCOD, COUNT(*) AS n_schools, \
         SUM(CAPACITYTO) AS total_cap FROM sch GROUP BY ADDRZIPCOD) \
         SELECT DISTINCT z.ZIPCODE, z.NAME, \
         COALESCE(cnt.n_schools, 0) AS n_schools, \
         COALESCE(cnt.total_cap, 0) AS total_cap \
         FROM z LEFT JOIN cnt ON substr(z.ZIPCODE, -5) = cnt.ADDRZIPCOD \
         ORDER BY n_schools DESC" limit=6
# top row: RALEIGH 27610 | RALEIGH | 17 | 8388.0
```

### Materializing a virtual layer as a GRASS vector map

```bash
v.db.virtual input=hospitals,zipcodes_wake alias=h,z \
  query="SELECT DISTINCT h.cat AS cat, h.NAME AS HOSPITAL, z.NAME AS ZIP_NAME \
         FROM h JOIN z ON CAST(h.ZIP AS INTEGER) = CAST(z.ZIPNUM AS INTEGER)" \
  geometry=hospitals output=hosp_virtual --overwrite
v.info -t map=hosp_virtual      # points=7
v.db.select map=hosp_virtual    # cat|HOSPITAL|ZIP_NAME + 7 rows
```

### Saving and re-running a virtual layer definition

```bash
v.db.virtual input=hospitals,zipcodes_wake alias=h,z \
  query="SELECT DISTINCT h.cat AS cat, h.NAME FROM h JOIN z \
         ON CAST(h.ZIP AS INTEGER) = CAST(z.ZIPNUM AS INTEGER)" \
  save=hosp_zip
v.db.virtual -l
v.db.virtual name=hosp_zip format=json limit=3
```

### Running a query stored in a file

```bash
v.db.virtual input=hospitals,zipcodes_wake alias=h,z \
  sqlfile=testsuite/data/sample_query.sql format=csv
```

## SEE ALSO

*v.db.select*, *v.db.connect*, *v.db.addtable*, *v.db.join*, *db.execute*,
*v.extract*, *v.geom*, *m.webmap.export*

## AUTHORS

程梓粤 (Cheng Ziyue)

赣南师范大学 (Gannan Normal University)

指导教师：王德辉 (Wang Dehui)，副教授

## ACKNOWLEDGMENTS

The author gratefully acknowledges Associate Professor Dehui Wang of Gannan
Normal University for his guidance and support throughout this work.

Last changed: 2026-12-25
