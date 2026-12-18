# Deciding what a template includes

Step 2's scope conversation turns what the user wants to share into include
paths, data paths and published-copy changes, which the worker's task file
carries. Ask in plain language, never listing files at the user.

## Contents

- What to include
- Apps built or installed here
- What data
- What to change in the published copy only
- Something not committed

## What to include

An app or feature, a skill, a chat behavior, a workflow, a service, config,
seed data: anything committed in the repo tree. You turn it into include
paths. For an app,
`uv run --no-sync app-manifest footprint system/apps/<package>/app.toml`
prints its directory, its supervisord programs and the skills, scripts and
docs it claims; propose those plus anything else the user named. Include a
program's own `system/supervisord.conf.d/<name>.conf`, never
`system/supervisord.conf`.

A skill the template publishes may follow shared references under
`.agents/shared/`. Each must be one the base already has, or be in the include
set: the assembly refuses any other (exit 8 in the failures file), since a
workspace created from the template would hold a skill pointing at nothing.

## Apps built or installed here

An app with a record (`system/config/apps/<name>.toml`) goes in as ordinary
files: its directory, the record, its generated program files and the link to
each skill it carries. Include all of them as they are. Do not regenerate or
hand-edit the generated files for the template: they match the manifest and
the record they travel with, and `uv run --no-sync app-install check` in the
adopter's workspace holds them to it.

- An app this workspace built arrives as one the adopter's workspace built:
  theirs to change, link and publish.
- Its record names this workspace's own repositories for the app when it has
  them (`dev_repo_url`, `published_repo_url`, `published_commit`,
  `published_version`). Those are the user's, not the adopter's: list
  emptying those four values in the record among the published-copy changes,
  so the adopter's workspace does not try to keep the user's repositories
  current.
- An app this workspace **installed** from someone else's repository cannot
  be updated in the adopter's workspace when it travels this way: what
  connects it to its publisher's repository is this workspace's history,
  which a template does not carry. Prefer leaving it out and naming it in the
  manifest's adaptation notes as something to add with
  `install-app <its upstream_url>`. Include it only when the template does not
  work without it, and say in the notes that it is fixed at that version until
  it is removed and installed again.

## What data

Personal data (anything about the user or real people: names, emails,
accounts, messages, contacts, private notes) is left out by default.
Non-personal data (seed, sample or reference data, fixtures, defaults, public
or synthetic datasets) is included by default, since it is what makes the
template useful. Anything near the line, or that you are unsure of: ask, never
guess.

## What to change in the published copy only

Hardcoded preferences, account or channel names, anything they would rather
not ship. Their live files stay as they are; the worker applies each change in
its worktree, and the recipe keeps it as a rule so an update replays it.

## Something not committed

A chat behavior that lives only in memory, this conversation, or
runtime-only state cannot go in as it is: the template is rebuilt from the
committed tree, so it would boot without the thing that made it worth
sharing. Suggest committing it first, usually by crystallizing it into a skill
with `crystallize-creation`, then include it like anything else.
