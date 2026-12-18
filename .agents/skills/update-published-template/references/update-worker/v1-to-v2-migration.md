# Migrating a published template from the older format

Your task file says `format: older format: migrate it`: the published tip has
no `template.toml`. An update always writes the current format. Do this before
you update the manifest for the new version.

## Contents

- What the older format looks like
- What the migration does
- What is not carried forward

## What the older format looks like

- One or more slug-named `inspiration-<slug>.md` files at the repo root, each
  with a sibling `inspiration-<slug>.svg`.
- The recipe is a fenced `yaml` block inside the markdown, under `## Recipe`.
- No `template.toml` anywhere: its absence, not a field inside it, is what
  identifies the format.
- The adaptation agenda is called `Holes`.

The template's own version (v1, v2, ...) keeps counting across the migration:
a template on its fourth publish is v4 whichever format it was in.

## What the migration does

1. `git mv` the target slug's manifest and thumbnail to `template.md` and
   `template.svg`.
2. Write `template.toml`, lifting the recipe out of the markdown into the
   `[recipe]` table and mirroring the front matter into `[template]`. Add one
   structured entry per `requires_` line already in the markdown
   (`[[requirements.permission]]`, `[[requirements.secret]]`,
   `[requirements.llm]`), so the two files agree; the validator enforces that.
   A `Holes` bullet becomes a `[[requirements.adaptation]]` entry.
3. Replace the markdown's `## Recipe` YAML block with a pointer to the TOML.
4. Merge `## Holes` and `## Prerequisites` into a single `## Requirements`
   section. Nothing is dropped: the `requires_` lines keep their exact form
   (the activation half, which the adopting agent acts on first and by
   itself), and the Holes bullets follow as the adaptation half.
5. Set `format: v2` in the markdown's front matter.
6. Leave `[environment]` empty unless this update itself adds a dependency:
   the older format declared none, and inventing declarations would be
   guessing at what the code needs.

## What is not carried forward

Any OTHER `inspiration-*.md` in the repo. The current format holds exactly one
manifest. Each superseded one becomes a `[[lineage]]` entry instead (its slug,
repo URL and the commit it was used at), which keeps it readable in the repo
where it is authoritative. One with no recoverable repo URL and commit gets no
entry: report it in your `done` report rather than inventing one.
