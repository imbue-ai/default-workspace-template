# A published template in the older format

A tip with no `template.toml` was published in the older manifest format (v1):

- one or more slug-named `inspiration-<slug>.md` files at the repo root, each
  with a sibling `inspiration-<slug>.svg`;
- the recipe as a fenced `yaml` block inside the markdown, under `## Recipe`:
  read `include`, `data_include`, `exclude` and `modification_rules` from
  there;
- the adaptation agenda called `Holes`, beside `Prerequisites`.

An update always writes the current format: there is no way to stay on the
older one. The worker migrates the template as part of this update (the task
file's `format:` line tells it to), which changes the user's repo, so name it
at the scope gate: the manifest moves to `template.md` and `template.toml`,
nothing in its content is dropped, and any other `inspiration-*.md` in the repo
becomes a lineage entry rather than a file. If one of those has no recoverable
repo URL and commit (it was only ever local), say so at the scope gate rather
than inventing an entry.

CLEANUP: delete this file, its pointer in Step 3, and the worker's migration
guide once no template this workspace published is in the older format.
