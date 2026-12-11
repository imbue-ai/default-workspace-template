# What changed between two syncs

Every sync commits to the store, and a commit's hash names the store exactly
as it was. To say what a refresh changed, keep the hash the earlier answer was
built from, next to that answer, and compare it with the newest. Don't dump
the store to compare it.

`$S` is the source's raw store, `$DATA_ROOT/<source id>/ingest/entities.doltlite_db`,
with `$DATA_ROOT` and the PATH from SKILL.md's shell setup. Pass `-readonly`
always, as when reading the copy.

```bash
datalib-doltlite -readonly "$S" "SELECT dolt_hashof('main')"   # the newest commit
datalib-doltlite -readonly "$S" "SELECT commit_hash, date, message FROM dolt_log() LIMIT 10"
# One table's rows added, modified or removed between two commits:
datalib-doltlite -readonly -json "$S" \
  "SELECT diff_type, to_id, json(to_payload) FROM dolt_diff_comments('<old>', '<new>')"
# Any query against the store as it was at a commit:
datalib-doltlite -readonly "$S/<old>" "SELECT count(*) FROM comments"
```

`diff_type` is `added`, `modified` or `removed`, and every column comes twice,
as `from_<column>` and `to_<column>`. Name both commits as arguments, as
above: a filter on `from_commit` or `to_commit` does something else. With no
hash kept, `dolt_log()` lists every commit with its time, and a sync's commit
message carries its run id.
