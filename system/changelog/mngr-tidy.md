Non-Python files are formatted by tidy (https://tidy.lukeed.com), a Rust port of prettier, in place of prettier.

- `system/scripts/format_files.sh up|check [paths]` formats or checks the tracked files tidy owns, and is the one list of what is covered; `system/scripts/tidy.sh` runs a pinned, checksum-verified tidy v2.2.1, downloaded on first use. The style lives in `tidy.json` (width 119, TOML indented by 4 with arrays kept as written, code embedded in Markdown left alone, prettier's defaults otherwise); `system/tidy.json` adds Tailwind class sorting for the frontends.

- Markdown is formatted only in the design documents (`docs/specs`, `docs/design`, `docs/system/blueprint`, `docs/system/specs`): the rest is read by a workspace's agents, whose tables tidy would pad with whitespace. `data/`, `.mngr/`, vendored code, recorded test data and generated contracts are left alone.

- A new `tidy` pre-commit hook formats staged files. A new `check-format` CI job checks every file, opt-in through the `ENFORCE_FORMAT` repository variable so workspace repos made from the template are not held to it; each frontend's `npm run format:check` still runs in CI regardless.

- The npm workspace drops prettier and prettier-plugin-tailwindcss. Mechanical commits format the repo; `.git-blame-ignore-revs` lists them so `git blame` skips them.
