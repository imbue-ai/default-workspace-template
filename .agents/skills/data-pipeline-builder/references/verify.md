# Verifying the tool, and its README

- **First, start the one whole-dataset run in the background**: a full load of
  the largest dataset into a scratch store, then `status`. Its loaded count
  must equal the input files minus the dropped ones in the ingestion log. Check
  it at the end; do not wait for it.
- **`test_pipeline.py`, table-driven** like the parse tests: one list of
  scenarios, each a name and a sequence of `load` calls over the **small**
  dataset, and one parametrized test asserting the export equals the full-load
  export: reverse order; one incremental step then one backfill step; reload of
  a loaded batch. The step-4 fixture is a second table, one row per batch
  ordering, and the test `retention.md` asks for goes in this file too. Adding a
  scenario is one line.
- **A spot check**, one more test sharing no code with `parse`: for 20 random
  records of the small dataset, the exported row equals the raw record for
  every pass-through and simple scalar field (identity, ids, titles, statuses,
  dates as strings). Any difference is a bug or a row in the judgment-call
  table.
- **The README**, at most 50 lines, written once: usage (full load,
  incremental, backfill, status, export, one line each), tables and columns
  with two queries, the step-1 output as Data notes, the judgment-call table
  (rule, contract line, count from the ingestion log), and the ingestion log
  format (the problem line `ingestion-errors.md` gives). No design rationale, no
  timings.
- **Say what you skipped** because a step's time was up.
