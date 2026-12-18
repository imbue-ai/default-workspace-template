---
name: update-installed-template
description: Pulls a newer version of a template this workspace adopted and merges it in, keeping the workspace's own changes to it. Use when the user wants to update, upgrade or pull the latest version of an adopted template. Not for one app installed on its own (update-installed-app).
metadata:
  author: imbue
---

# Update an installed template

This workspace adopted a template earlier: it was created from the template's
repo, or merged one in with `use-template`. The publisher has since shipped a
newer version. This pulls that version from the template's repo and merges it
in WITHOUT discarding the adaptations this workspace made to it.

A template shares a whole workspace. One app added on its own with
`install-app` (`state` `installed` or `modified` in
`uv run --no-sync app-install list`) is not a template: its newer version is
the `update-installed-app` skill's.

A template's own versions (v1, v2, v3, ...) count its publishes, and an
adopter can jump from v1 to v3. The manifest format has versions too (the
current one is v2); they are unrelated.

## Standing rules

1. **Nothing from the newer version runs before the user trusts it.** A newer
   version can introduce mistakes or malicious code the one already trusted did
   not have, so Step 2's gate comes before any fetch or merge.
2. **The update never merges straight into the live tree.** It is merged and
   checked in a throwaway worktree, and only the checked commit lands. The one
   exception is a merge that conflicts: it is redone in the live tree to resolve
   it with the user, as `.agents/shared/references/merging-a-template.md`'s
   "Trying the merge" says.
3. **The user's adaptations survive.** A conflict between the newer version and
   an adaptation is settled with the user, never by taking a side
   mechanically.
4. **Never pass `--allow-unrelated-histories`.** This workspace shares the
   template's history; a merge with no shared base means the wrong repository.

## Steps

1. Identify the adopted template and the newer version
2. The trust gate -- ends the turn
3. Bring the newer version in
4. Install anything the newer version added
5. Resolve requirements interactively
6. Record the update
7. Commit

## Step 1: Identify the adopted template and the newer version

- **The manifest.** The adopted template's manifest is at the repo root:
  `template.md`, with `template.toml` and `template.svg`. Read its front matter
  and its "Adaptation history" to see what this workspace adopted and has
  changed since. Slug-named `inspiration-<slug>.md` files instead are the
  older format: read `references/older-templates.md`.
- **The repo and the target version.** The repo URL is in `template.toml`'s
  `[origin]`, or under the slug in `docs/VERSION_HISTORY.md`'s
  `## Adopted templates`; when neither records it, ask the user for the
  template's URL, as `use-template` takes one. Default to the **newest**
  published version: the repo's `main` tip, or equally its highest
  `template/<slug>/v<n>` tag (the slug is `template.toml`'s
  `[template].slug`). Note `<n>`; Step 6 records it. Nothing is fetched yet:
  the remote's tags are listed by `git ls-remote --tags <git-url>`.
- **What changed** (optional but preferred). The newer manifest's "Publication
  history" lists what each version changed. When you can read it without
  fetching code (a public repo's
  `https://raw.githubusercontent.com/<owner>/<repo>/HEAD/template.md`),
  summarize for the user what lies between their version and the target;
  otherwise do so after the fetch in Step 3.

## Step 2: The trust gate

A template is code published by ANOTHER user, in a repo outside Imbue's
control. **Imbue does not review, verify or vouch for templates**, and that is
as true of an update as of a first adoption: a newer version can introduce
mistakes or malicious code (data exfiltration, destructive commands, hidden
network calls). Reading it cannot detect that, so the only safeguard is the
user's informed consent.

Tell the user, in plain language, that you are about to pull a newer version
of third-party code that Imbue has not verified and that could be malicious
into their workspace; name the repo URL and the version; and ask them to
confirm they trust that source and want to go ahead. End your turn. If they
decline, stop. This is informed consent, not a security guarantee.

## Step 3: Bring the newer version in

Before the first command, read `.agents/shared/references/merging-a-template.md`
and follow its sections in order, from fetching through landing, never passing
`--allow-unrelated-histories` to the trial. Its merge conflicts are
requirements for Step 5, as are the review findings that file calls
requirements. An app from an older template (no `uv.lock` of its
own) is converted as `.agents/shared/references/python-packaging-migration.md`
says, under "A user app, service or lib".

## Step 4: Install anything the newer version added

A newer version can declare packages the one before did not. Diff
`[environment]` in `template.toml` against what you had, and install the
additions as the shared file's "Installing what the template declares" says.
Never remove a package the newer version dropped. A manifest in the older
format declares no environment, so this step does nothing for one.

## Step 5: Resolve requirements interactively

A requirement is every merge conflict from Step 3 (where the update and this
workspace's adaptations collided), each review finding the shared file calls
one, plus anything the newer manifest flags as newly missing or stubbed. Work through them with the user one
at a time: translate each into non-technical terms, ask how they want it
resolved when you are unsure, especially when the newer version collides with
an adaptation they made, and make the change. Resolve the obvious ones
yourself and keep moving.

## Step 6: Record the update

**Append** a dated entry to `template.md`'s "Adaptation history", below the
earlier ones, and never rewrite the rest of the file:

```markdown
### <YYYY-MM-DD> -- updated to v<n> from the template's remote
<what the update brought in / which conflicts arose and how they were reconciled
against this workspace's adaptations>
```

Then record which version this workspace is now on, with the `<n>` from Step 1
(take it from the remote's manifest or tag, never by counting local lines):

```bash
uv run --no-sync .agents/shared/scripts/agents_shared/record_adoption.py \
    --slug <slug> --repo-url "github.com/<owner>/<repo>" --version <n> \
    --note "<one line: what this update brought / how it was reconciled>"
```

It writes the line under `docs/VERSION_HISTORY.md`'s `## Adopted templates`
(adding the slug's heading on its first update, since the first adoption
records nothing there), and recreates a deleted ledger from the shipped
starter. `already recorded` means a retried update recorded this version
already: leave the ledger as it is, and skip committing it.

## Step 7: Commit

One plain local commit for the whole update (with GitHub sync on, the
post-commit hook handles any push): the merged-in tree, the skill marks from
the landing, the resolved requirements, the manifest with its new "Adaptation
history" entry, and `docs/VERSION_HISTORY.md`. Stage the ledger **by name**,
never `git add -A` as part of recording, and never a merge, checkout or reset.
