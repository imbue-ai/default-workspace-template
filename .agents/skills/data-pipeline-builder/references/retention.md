# Retention: bounding what the tool grows

Everything the tool appends to grows without limit across runs: the store, the
batch ledger, and `<store>.ingest.jsonl`. Give each a bound and enforce it
inside `load`, in the same run that writes, never as a separate cleanup chore
someone must remember:

- **Store and ledger**: pick the bound from the consumer's needs (records whose
  version date is within N months, or the newest M batches). Prune a record's
  rows and its ledger entries in the same transaction, so `status` never
  reports a batch whose rows are gone. "Keep everything" is valid only when the
  task says the dataset is finite; state that in the README either way.
- **Ingestion log**: on each load, drop the lines belonging to batches the
  ledger no longer retains (their counts survive in the ledger rows while those
  remain).
- One test in `test_pipeline.py` loads past the bound and asserts the oldest
  entries are gone and the retained ones intact.
- `status` states the bounds, so limits are never secret.

The raw input batches are the archive, not the tool's to delete; the pruned
store stays rebuildable from them.
