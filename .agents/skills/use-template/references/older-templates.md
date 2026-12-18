# Older templates: what differs, and when each difference can go

A template published by an older workspace can differ from what the steps
expect. Each section is one such difference; the step that found it sent you
here.

## Contents

- Reading an older manifest
- An `mcp-servers.json` in the template
- A secret entry with only a name

## Reading an older manifest

A repo with no `template.toml` is the older manifest format (v1): one or more
slug-named `inspiration-<slug>.md` files (each with an `.svg`), the recipe as a
YAML block inside the markdown, and no TOML at all.

- **Which manifest.** With several, take the latest slug the repo's welcome
  skill (`<template>/.agents/skills/welcome/SKILL.md`, where `<template>` is
  the template's tree: this workspace's root on the template path) names when
  it ships one,
  treat the others as already-adapted reference material, and ask the user when
  it is ambiguous.
- **What it says.** Read the markdown as it is: front matter (`title`,
  `description`, `thumbnail`, and optionally `format`), then the sections.
  Older manifests may say `Apps included` for `How it works`, `Permissions it
  may need` for `Prerequisites`, `Holes` for `Requirements`, and have no `How
  to adapt it`. `Prerequisites` is the activation half and `Holes` the
  adaptation half.
- **No environment.** It declares none, so there is nothing to install.
- **No TOML.** Never write a `template.toml` for it: that would mean parsing
  someone else's hand-written prose into a validated schema. It becomes the
  current format when its own publisher next updates it. Step 7's `[origin]`
  table has no file to go in; the `Adaptation history` entry still does.

CLEANUP: remove once no published template a workspace may adopt is in the
older format.

## An `mcp-servers.json` in the template

A template that still carries an `mcp-servers.json` predates the current
guidance: the servers in it are not connected. A hosted one is a latchkey
connection to request as the `connect-external-service` skill says for MCP
servers; one that runs as a package is replaced by the service's API through
that skill.

CLEANUP: remove once no published template a workspace may adopt carries an
`mcp-servers.json`.

## A secret entry with only a name

A `[[requirements.secret]]` with only a `name` and no `file` is one bare
variable: request it as a file named after the app.

CLEANUP: remove once no published template a workspace may adopt has a
secret entry without a `file`.
