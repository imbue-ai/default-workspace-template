# The ingestion-error contract

A bad record must never stop a load, and must never vanish silently. Route
every problem through one sink, `problem(batch, where, field, reason)`, and:

- An unreadable file, a non-object document, or a record with no usable
  identity is **dropped**. A field that fails its coercion is **nulled**. A
  value whose type the contract does not cover (a dict where a list is
  declared) is nulled, not passed through. Each is one problem line:
  `{"batch", "path" or identity, "field", "reason", "sample": first 80 chars}`.
- The problems go to an ingestion log next to the store
  (`<store>.ingest.jsonl`, appended, one JSON line each) and their counts into
  the batch ledger row.
- `load` prints one summary line to stdout per batch: records read, loaded,
  dropped, fields nulled, and the log path. `status` (and `status --json`)
  reports the totals. `docs_ingested` counts loaded records only.
- Exit non-zero only when nothing could be done (store unwritable, batch
  missing) or when a batch looks systematically broken (say more than 20% of
  its records dropped): print the log path and stop, so a schema change is not
  swallowed.

The point is one pass: run the load once, read the log, fix the parser for
every reason it lists, re-run with `--force`. One parse test asserts that a
record failing a coercion is logged and nulled rather than raised.
