# A template's manifest

A template has exactly one manifest, at the repo root, in three files:
`template.md` (prose), `template.toml` (the machine-readable half) and
`template.svg` (the thumbnail).

## Contents

- The two files
- Requirements: activation and adaptation
- Environment
- Base and lineage

## The two files

`template.toml` is authoritative for the template's identity, its `[recipe]`,
its `[requirements]`, the `[environment]` it needs installed, its `[base]` and
the `[[lineage]]` of templates it was built on. Read `template.md` beside it
for the prose: `What it is`, `How it works`, `Requirements`, `Environment`,
`How to adapt it` and `Adaptation history`.

On the template path (this workspace was created from the template), tell the
user in plain language what the template is and what it needs from them, then
ask how they want to adapt it: the manifest's "How to adapt it" section is the
script for that conversation.

## Requirements: activation and adaptation

`Requirements` holds two kinds of entry, handled at different times. The kind
is a property of the entry, not of the section it sits in:

- **Activation**: the machine-readable `requires_permission:`,
  `requires_secret:` and `requires_llm:` lines, mirrored in the TOML as
  `[[requirements.permission]]`, `[[requirements.secret]]` and
  `[requirements.llm]`. You act on these yourself, first, before asking the
  user anything.
- **Adaptation**: the prose bullets, mirrored as `[[requirements.adaptation]]`.
  Design gaps the author left to work through WITH the user, after activation.

## Environment

`Environment` is not a decision at all: it is what must be INSTALLED, declared
in the TOML's `[environment]` and installed during activation, not resolved by
hand.

## Base and lineage

`[base]` names the template commit the template was published on and the
shared references its skills follow; the review during the merge reads it.
`[[lineage]]` is provenance, not work: the templates this one was built on,
each with a repo URL and the exact commit it was used at, kept because a new
manifest replaces its predecessor rather than accumulating beside it. Follow a
link only to understand where something came from; there is nothing to adopt
there.
