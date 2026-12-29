# The Datalib app, its API, and the backup

`$DATA_ROOT` is the data root SKILL.md's shell setup sets.

## Contents

- The app
- The API
- The store and the workspace backup

## The app

The Datalib app is the user's way in. Its Manage screen shows every source and
its sync state, and its Add/Edit source wizard writes the same config, so a
source the user adds there is one you can query, and a sync you file is one
they can watch. A source the wizard adds gets a render step too, which fails
here (SKILL.md's "When datalib fits" says why); the Manage row shows that
failure, and the download beside it runs.

On a config with no grid and search index, which is what `--ingest-only`
leaves, the app shows the sources, their syncs and the logs, and has no search
box, Library tree or documents. A line under its toolbar says so; it is not a
fault.

```bash
uv run --no-sync workspace-layout open datalib
```

The window signs itself in. If it is empty or missing from the launcher,
`supervisorctl status datalib` says why: `STOPPED` means it was never started,
and one that keeps exiting is missing its binary (run the install script,
`.agents/skills/datalib/scripts/install_datalib.sh`).

## The API

The same server answers `http://127.0.0.1:8731`, and every route needs the
bearer token at `$DATA_ROOT/system/api-token`:

```bash
curl -sS -H "Authorization: Bearer $(cat "$DATA_ROOT/system/api-token")" \
  http://127.0.0.1:8731/api/health
```

Its endpoints are in datalib's agent guide (`references/datalib-docs.md` says where it is).

## The store and the workspace backup

The store rides the workspace backup. It is rebuildable by re-syncing, so if
it bloats snapshots, add `**/data/.mirrored-data` to the `excludes` in
`data/system/backup.toml` along with the default patterns, which a list there
replaces (`system/services/host_backup/README.md`).
