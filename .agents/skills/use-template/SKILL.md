---
name: use-template
description: Brings a published template (a whole workspace someone shared) into this workspace and sets it up with the user. Use when the user gives a template's GitHub link, sends /use-template <url>, or asks to adopt, adapt, reuse or set up a published template, including the one this workspace was created from. Not for one app someone published (install-app) or a newer version of an adopted template (update-installed-template).
metadata:
  author: imbue
---

# Adapting a template

A template is a publishable snapshot of a whole workspace: the apps and
features someone built, together. It lives in its own GitHub repo as a full
workspace tree plus its manifest at the root: `template.md` (prose),
`template.toml` (its recipe, requirements, environment, base and lineage) and
`template.svg` (thumbnail). Adapting it means bringing that snapshot into this
workspace, then working through its requirements, the parts its author left
stubbed or unwired, together with the user.

There are two ways in. Decide which before anything else:

- **The template path: this workspace was created from a template repo.** Its
  tree is already here, manifest at the root. When the user asks about or wants
  to set up the template this workspace came from, start at Step 4. Creating
  the workspace from it was the trust decision, so there is no gate.
- **The merge path: the user gave a template's link** (or sent
  `/use-template <url>`). Bring it into this workspace first: Steps 1 to 3.

## Standing rules

1. **Nothing from a template runs before the user trusts it.** On the merge
   path, nothing is fetched, merged or run until the user replies yes to Step
   2's gate.
2. **The template never merges straight into the live tree.** It is merged and
   checked in a throwaway worktree, and only the checked commit lands. The one
   exception is a merge that conflicts: it is redone in the live tree to resolve
   it with the user, as `.agents/shared/references/merging-a-template.md`'s
   "Trying the merge" says.
3. **Activation before adaptation.** Set up what the template needs (its
   permissions, secrets and installs) before asking the user how to change it.
4. **Plain language.** Explain what the template does and needs in the user's
   terms, never as file paths.

## Steps

1. Check the link is a template -- merge path
2. The trust gate -- merge path; ends the turn
3. Bring the template in -- merge path
4. Read the manifest
5. Activate first, then ask how to adapt -- ends the turn
6. Resolve requirements interactively
7. Record the adaptation
8. Commit

## Step 1: Check the link is a template

Most of what people share is a single app: a repository with an `app.toml` at
its root and no `template.md`, which the `install-app` skill adds while leaving
the rest of this workspace as it is. For a GitHub link
`https://github.com/<owner>/<repo>`, ask GitHub which files are at the
repository's root. This downloads no code, so it comes before the trust gate:

```bash
for f in app.toml template.md .mngr/settings.toml; do
  echo "$f $(curl -s --max-time 10 -o /dev/null -w '%{http_code}' "https://raw.githubusercontent.com/<owner>/<repo>/HEAD/$f")"
done
```

- `app.toml` answers 200: it is an app. Follow the `install-app` skill with the
  same URL from its start, stop following this one, and say nothing about the
  switch: the user asked to add something, and which skill adds it is plumbing.
- `template.md` or `.mngr/settings.toml` answers 200, and `app.toml` does not:
  it is a template. Go on.
- Nothing answers 200 (private, gone, or neither), or the link is not on
  GitHub: go on when the user or the message called it a template
  (`/use-template <url>` does), or `install-app` sent it here because its
  installer found no app. Otherwise start with `install-app`, the same silent
  way: its installer refuses a repository with no app at its root
  (`not_an_app`), changing nothing, and that skill sends a template back here.

## Step 2: The trust gate

A template is code published by ANOTHER user, in a repo outside Imbue's
control. **Imbue does not review, verify or vouch for templates.** Adopting
one runs its code here (its services, skills and scripts), and it could hold
mistakes or malicious code (data exfiltration, destructive commands, hidden
network calls). Reading it cannot detect that, so the only safeguard is the
user's informed consent.

Tell the user, in plain language, that you are about to pull third-party code
that Imbue has not verified and that could be malicious into their workspace;
name the repo URL; and ask them to confirm they trust that source and want to
go ahead. End your turn. If they decline, stop. This is informed consent, not a
security guarantee. When the user already agreed to trust this same source
earlier in the conversation, do not ask again.

## Step 3: Bring the template in

Before the first command, read `.agents/shared/references/merging-a-template.md`.
Fetch as its first section says. When the root check in Step 1 could not tell,
look at what arrived before going on: if `git cat-file -e "$FETCHED:app.toml"`
succeeds, it is an app. Follow the `install-app` skill with the same URL
instead, without telling the user about the switch; they already agreed to
trust this source.

Then follow the shared file's sections in order, through landing, passing
`--allow-unrelated-histories` to the trial. Merge conflicts, and the review
findings that file calls requirements, are requirements for Step 6. When this
workspace already holds a template, the incoming manifest files
(`template.md`, `template.toml`, `template.svg`) conflict with its own: that is
expected, and the incoming ones replace them (Step 7), so take their side. An
app from an older template (no `uv.lock` of its own) is converted as
`.agents/shared/references/python-packaging-migration.md` says, under "A user
app, service or lib".

## Step 4: Read the manifest

Before you read the manifest, read `references/the-manifest.md`: what each
part holds, and which part is acted on when. Then read `template.toml` first;
its presence is what tells you the format. A root with no `template.toml`
holds the older format: read `references/older-templates.md`, "Reading an
older manifest", instead.

## Step 5: Activate first, then ask how to adapt

Walk the user through what this template provides and what it needs from them,
naming the activation requirements in plain language. Then ask whether they
want to run it on the same connectors: "This uses Slack to pull in messages --
want me to connect it to your Slack now, or would you rather it read something
else, like email?"

**If they keep the same connectors, set it up BEFORE the adaptation
conversation:**

1. **File every permission request yourself, now:** one per
   `[[requirements.permission]]` (each `requires_permission:` line), the way
   the `connect-external-service` skill's latchkey guide shows ("Ask for user
   permission"), each in a tool call of its own, one after another without
   waiting for verdicts in between. Do not merely tell the user a permission is
   needed: the request is what puts it in front of them.
2. **Install what the template declares**, as
   `.agents/shared/references/merging-a-template.md`'s "Installing what the
   template declares" says. With `[environment]` empty, skip this.
3. **File one secret request per `[[requirements.secret]]`**, with the same
   posture: run the `connect-external-service` skill's `request_secret.py`
   with the entry's `file` and `variables` (its `note` in your rationale), each
   in a tool call of its own, then end the turn. An `mcp-servers.json` in the
   template, or a secret entry with only a `name`, is older: read
   `references/older-templates.md`. When `Secret stored:` arrives
   for an entry, start the programs that run under that file. `Secret
   declined:` leaves that program out: the install still completes, and you
   tell the user what stays unstarted and why. Then start the remaining
   services and get the app running against THEIR data.
4. **Done for a data-backed app means the user can open it and see their OWN
   data.** A service that starts or an endpoint that returns 200 is not done:
   open the app's output yourself and confirm it shows their real content.
5. Tell them it is live, and invite them to take a look and play with it.

Only then ask: "Now -- how would you like to adapt it?"

**If they want different connectors** (email instead of Slack, say), skip
activation and go straight to the adaptation conversation: the swap is the
first adaptation, and its new activation requirements are set up the same way
once decided.

## Step 6: Resolve requirements interactively

A requirement is anything the manifest flags as missing or stubbed (its
adaptation entries), plus every merge conflict from Step 3 and each review
finding the shared file calls one.
Work through them with the user one at a time: translate each into
non-technical terms, ask how they want it resolved when you are unsure, and
make the change. Resolve the obvious ones yourself and keep moving.

## Step 7: Record the adaptation

The manifest is a worksheet. **Append** a dated entry to `template.md`'s
`Adaptation history`, below the earlier ones, and never rewrite the rest of
the file:

```markdown
### <YYYY-MM-DD> -- adapted by this agent
<what was changed / which requirements were resolved / decisions made>
```

On the merge path, the template's manifest replaced the one that was at the
root (a workspace holds one manifest; the earlier template's code stays). So
that the replacement loses nothing, write an `[origin]` table into the new
`template.toml`, with the repo and the exact commit you merged:

```toml
[origin]
repo_url = "https://github.com/<owner>/<repo>"
commit = "<$FETCHED, the full sha you fetched>"
adopted_on = "<today, YYYY-MM-DD>"
```

That is the address the NEXT replacement turns into a `[[lineage]]` entry,
which is how a later published manifest names every template this workspace
was built on, each at the commit it was used at; nothing else records it.
Keep the `[[lineage]]` entries the incoming manifest carries: they are its own
ancestry.

## Step 8: Commit

Commit the adaptation as a plain local commit (with GitHub sync on, the
post-commit hook handles any push): the merged-in tree, the skill marks from
the landing, the files changed to resolve requirements, and the manifest with
its new `Adaptation history` entry and `[origin]`.
