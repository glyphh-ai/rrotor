# aggregate

A pipeline as a program, with DuckDB (`docs/concepts/duck.md`): the order exports in its folder, added up by region
and kept as a table, each hour.

- `refresh` reads every `orders/*.csv` in the program's own folder with `ctx.duck.file("orders/*.csv")` (a file is a
  parameter of the statement, never a path in it), adds the orders up by region and keeps the answer as the table
  `revenue_by_region` with `ctx.duck.execute`. The table is made anew each time: run again, it holds the same rows.
- `revenue {region?}` reads that table with `ctx.duck.query`: every region's orders and revenue, or one's.
- Its manifest says `"duck": "write"`: rrotor keeps the program's one DuckDB database and runs each statement, and
  DuckDB is not in the sandbox. A program that only reads says `"duck": "read"`.
- Its schedule `each_hour` has the runtime call `refresh` at twenty past every hour.

This is not a pipeline engine. DuckDB is one more thing a program declares and calls; the pipeline is the program:
versioned (a deploy is a version, and the one before is there to go back to), scheduled by its manifest, and held
to its rules like any other (its own files, its declared hosts, its limits, the access plan for anything that is not
its own).

`files/` seeds its folder on the first deploy. Its tests run without a sandbox, on a real DuckDB kept in memory
(`rrotor.testing.FakeDuck`), and hold what the table says to the same sums done in plain Python over the export:

```sh
uv run pytest examples/aggregate/tests --no-cov -p no:cacheprovider --import-mode=importlib
```
