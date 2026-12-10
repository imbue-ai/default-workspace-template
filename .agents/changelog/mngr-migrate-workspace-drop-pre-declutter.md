`migrate-workspace` no longer migrates from a pre-declutter workspace (one created from `minds-v0.3.9` or earlier): none is left.

- `detect-layout` reports `current` or `unknown`. A pre-declutter tree is `unknown`, and the migration stops there as it does for any tree it cannot describe.

- The `map-paths` and `rewrite-refs` subcommands, the old-to-new path map behind them and `references/pre-declutter-layout.md` are removed. The `--layout` option is gone from `baseline-diff`, `copy-data`, `state-entries` and `restore-desktops`, and the worker's task file no longer carries `source_layout`.

- `baseline-diff` lists each entry by its status and path only, and `list-jobs` reports each schedule line as the old workspace wrote it (`line`), without a rewritten copy.

- `audit-scan` no longer looks for the old tree's paths or the skills renamed with it. What it still finds of that kind, the removed desktop helper `layout.py` and the old `latchkey` skill, is one kind, `retired-name`.

- `list-ports` reads only the current registry (`data/.state/apps.toml`, `[[apps]]`) and `system/supervisord.conf` with its drop-ins.
