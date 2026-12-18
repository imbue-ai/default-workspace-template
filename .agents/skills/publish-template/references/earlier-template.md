# Publishing over an earlier template

This workspace already has a `template.toml`: it adopted a template, or
published one before. A new publish replaces it rather than adding a second.

What carries over is the lineage. The assembly copies the outgoing manifest's
`[[lineage]]` entries, plus one for the outgoing manifest itself when it has
an `[origin]` (the template this workspace adopted). So the new manifest names
every template it was built on, each with the repo and commit where it can
still be read. The superseded template's code stays in the tree; only its
manifest is replaced.

A manifest this workspace published itself has no `[origin]` and contributes
no link. If that link matters, add a `[[lineage]]` entry for it by hand to the
new `template.toml` in `$WT` before the push.

A slug-named `inspiration-<slug>.md` at the root is the older manifest format,
which has no `[origin]` either; treat it the same way.

CLEANUP: drop the paragraph on `inspiration-<slug>.md` once no workspace still
holds an older-format manifest.
