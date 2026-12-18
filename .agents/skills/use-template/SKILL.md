---
name: use-template
description: Adapt an existing template (a published snapshot of a whole workspace from another agent -- its apps, skills, services and config together) into this agent, resolving its requirements interactively. Use when the user gives a template's git URL, or asks to adopt/adapt/reuse a published template. For one app someone published (a repository with an app.toml at its root), use install-app instead.
metadata:
  author: imbue
  exempt-checks: size paths
  exempt-reason: awaiting-restructure
---

# Adapting a template

Version: v2 (templates flow). This versions the publish/adopt flow and the
manifest format. This skill reads BOTH:

- **v2** -- exactly one slug-free `template.md` + `template.toml` +
  `template.svg` per repo. The TOML is authoritative for the recipe, the
  requirements, the environment to converge, and the lineage.
- **v1** -- the older format, which could accumulate several slug-named
  `inspiration-<slug>.md` (+ `.svg`) in one repo, the
  recipe as a YAML block inside the markdown, and no TOML at all. Absence of
  `template.toml` is what identifies it. Still adopted exactly as before;
  nothing writes this format any more.

A template is a publishable, reusable snapshot of a whole workspace: the apps and
features an agent has built, together. It lives in its own GitHub repo as a real default-workspace-template tree
plus its manifest at the repo root -- `template.md` with a
`template.svg` thumbnail (v2 adds `template.toml`; a v1 repo instead has
slug-named `inspiration-<slug>.md`, possibly several). Adapting a template means bringing
that snapshot into *this* agent and then working through its "requirements" — the parts
the original author left stubbed or unwired — together with the user.

All git commands run with cwd = the repo root (`/home/user/workspace`).

## Contents

- Check that the link is a template (a URL given)
- Two entry points
- 0. Trust gate — confirm before merging in (merge path B only)
- 1. Bring in the template, verified in a worktree (merge path only)
- 2. Read the manifest
- 3. Activate first, then ask how to adapt
- 4. Resolve requirements interactively
- 5. Append a dated worksheet entry
- 6. Override and lineage
- 7. Commit

## Check that the link is a template (a URL given)

Most of what people share is a single app, not a whole workspace. A published
app is a repository with an `app.toml` at its root and no `template.md`; that
one goes to the `install-app` skill, which adds that one app and leaves the
rest of this workspace as it is.

When you were given a GitHub link `https://github.com/<owner>/<repo>`, ask
GitHub which files are at the repository's root before anything else. This
downloads no code, so it comes before the trust gate (§0):

```bash
for f in app.toml template.md .mngr/settings.toml; do
  echo "$f $(curl -s --max-time 10 -o /dev/null -w '%{http_code}' "https://raw.githubusercontent.com/<owner>/<repo>/HEAD/$f")"
done
```

- `app.toml` answers 200: it is an app. Follow the `install-app` skill with
  the same URL from its start, stop following this one, and say nothing about
  the switch: the user asked to add something, and which skill adds it is
  plumbing.
- `template.md` or `.mngr/settings.toml` answers 200, and `app.toml` does
  not: it is a template. Go on here.
- Nothing answers 200 (the repository is private, gone, or neither), or the
  link is not on GitHub: this check cannot tell. Go on here when the user or
  the message called it a template (`/use-template <url>` does), or the
  `install-app` skill sent it here because its installer found no app. Otherwise
  start with `install-app`, the same silent way: its installer refuses a
  repository with no app at its root (`not_an_app`), changing nothing, and
  that skill then sends a template back here.

## Two entry points

There are two ways this skill starts. Figure out which one applies before doing
anything else.

**A. Template path — this agent was created from a template repo.** The agent
already has the template's tree at its root (it *is* the template repo), so
there is nothing to fetch; the manifest (`template.md`, with `template.toml`
beside it in v2) is at the repo root. When the user asks about or wants to set
up the template this agent came from, read the manifest, tell them in plain
language what the template is and what it needs from them, and ask how they
want to adapt it. The manifest's "How to adapt it" section is the script for
that conversation.
A v2 repo has exactly one `template.md`, so there is nothing to choose:
adapt it. (Only an older v1 repo can hold several slug-named
`inspiration-<slug>.md` files; there, take the latest slug named in the repo's
welcome skill (`.agents/skills/welcome/SKILL.md`) when it has one, treat the
others as already-adapted reference material, and ask the user if it is
ambiguous.) Skip step 1 below (the tree is already here) and go straight to
reading the manifest.

**B. Merge path — the user gave you a template's git URL.** Bring the
template into the *current* agent at the repo root, then adapt it. Do step 1
below to merge it in.

## 0. Trust gate — confirm before merging in (merge path B only)

A template is code published by ANOTHER agent's user, in a repo outside
Imbue's control. **Imbue does not review, verify, or vouch for templates.**
Adopting one runs its code in this agent -- its services, skills, and scripts --
and it could contain mistakes or malicious code (data exfiltration, destructive
commands, hidden network calls). You cannot detect that by reading it, so the
only safeguard is the user's informed consent.

When the user already agreed to trust this same source earlier in the
conversation, do not ask again: go on to §1.

On the **merge path (B)**, BEFORE any fetch, merge, or execution in §1, tell the
user in plain language that you are about to pull third-party code that **Imbue
has not verified and that could be malicious** into their agent; name the repo
URL; and ask them to confirm they trust that source and want to proceed. Do NOT
fetch, merge, or run anything from the template until they reply yes. If they
decline, stop here. This is informed consent, not a security guarantee -- you
are telling the user you cannot vouch for the code, not certifying it is safe.

The **template path (A)** needs no such gate: creating an agent from a
template repo WAS the trust decision, so an agent already built from one is
treated as trusted -- go straight to adapting it.

## 1. Bring in the template, verified in a worktree (merge path only)

Only after the trust gate (§0). The template is unverified third-party code,
so NEVER merge it straight into the live tree: do the merge in an ISOLATED
worktree, confirm it went well there, and only then bring the verified result
into `/home/user/workspace`. This mirrors how `update-self` validates an upstream merge off the
live tree before landing it.

Do NOT use `git subtree add --prefix=.` — subtree does not support the repo root
as its prefix and errors out. First fetch the template's branch (fetch only
moves objects into the local store; it changes no working tree):

```bash
git remote add template <git-url>        # or a uniquely-named remote if 'template' is taken
git fetch template <branch>              # branch from the template repo (default: main)
```

If the repo is private, the anonymous fetch fails with an auth error. Route git
through the latchkey gateway instead (it proxies GitHub's git endpoints with the
credential injected server-side; needs the `github-git` / `github-git-read`
permission -- initiate it yourself like any other latchkey permission request,
per the `connect-external-service` skill). Fetch the
URL directly rather than persisting a gateway-URL remote:

```bash
git -c "http.extraHeader=X-Latchkey-Gateway-Password: $LATCHKEY_GATEWAY_PASSWORD" \
    ${LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE:+-c "http.extraHeader=X-Latchkey-Gateway-Permissions-Override: $LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE"} \
    fetch "$LATCHKEY_GATEWAY/gateway/https://github.com/<owner>/<repo>.git" <branch>
```

When the link check before §0 could not tell, look at what arrived: if
`git cat-file -e FETCH_HEAD:app.toml` succeeds, it is an app, not a template.
Remove the remote you added and follow the `install-app` skill with the same
URL, without telling the user about the switch; they have already agreed to
trust this source.

Now merge it in a throwaway worktree branched off `HEAD`, where it is checked
before it can touch the live tree:

```bash
uv run --no-sync .agents/shared/scripts/agents_shared/merge_template.py trial \
    --fetched "$(git rev-parse FETCH_HEAD)" --allow-unrelated-histories
```

It merges there, keeps this workspace's own `docs/VERSION_HISTORY.md` where the
template's empty one collides with it, and checks the merged tree boots
(validating `system/supervisord.conf` without launching the daemon). On success
it prints the worktree's path as `worktree` in its JSON; note it as `$WT`.

- **Exit 3, merge conflicts** (the paths are printed): these are HOLES, not a
  hard failure: they mark where the template and this agent's tree disagree.
  The worktree is already removed. Do NOT resolve them mechanically or land a
  half-merged tree -- tell the user what conflicts (step 4, plain language), and
  only then redo the merge in `/home/user/workspace`
  (`git merge --allow-unrelated-histories --no-edit <the fetched sha>`) and
  resolve it interactively with them. Once that merge is committed, run the
  review below with no `--worktree`.
- **Exit 5, the merged tree does not boot**: the template broke this agent (a
  wiring mistake, or something hostile). STOP: tell the user plainly; nothing
  reached `/home/user/workspace`.

**Review what the template relies on**, in the merged tree:

```bash
uv run --no-sync .agents/shared/scripts/agents_shared/review_template.py \
    --fetched "$(git rev-parse FETCH_HEAD)" --worktree "$WT"
```

It lists the shared references the template's skills follow, with the diff of
each one that differs here from the template's base, and the commands and
skills the template's base has that this workspace does not, with each line of
the template's own files that names one. For each finding:

- **A shared reference that differs:** read the template's skills against this
  workspace's version. Where a skill no longer fits it, that is a requirement
  (step 4).
- **A retired name with a stated replacement** (a command whose code now runs
  under another name, a renamed skill): rewrite the use in `$WT` and commit
  there; it lands with the merge.
- **Any other hit:** a requirement to settle with the user (step 4). Do not
  guess a rewrite.

**Check the merge went well, in `$WT`:**

- **An app from an older template** (one that is a root workspace member in the template's
  layout, with no `uv.lock` of its own) needs converting to a standalone project with
  `uv run --no-sync user-package-migration migrate`, once the root venv is synced
  (`.agents/shared/references/python-packaging-migration.md`, "A user app, service or
  lib"); until then it fails to start. When resolving a conflict in the root
  `pyproject.toml`, keep this workspace's explicit `members` list, never the template's
  globs.
- **Apps the template carries with a record.** A template holds each app its
  publisher's workspace built as ordinary files: the app's directory, its
  record (`system/config/apps/<name>.toml`), its generated program files and
  the links to its skills. They arrive as apps this workspace owns. Check
  them against what is already here, in the worktree. Run the installer from
  the repo root and point it at the worktree, which has no environment of its
  own to run it from:

  ```bash
  uv run --no-sync app-install --repo-root "$WT" check
  ```

  `inconsistent` names each problem. Two apps on one port (the template's
  app was given a port this workspace already uses) is settled by
  `uv run --no-sync app-install --repo-root "$WT" regenerate`, which moves the
  app whose record is newer and rewrites its program file; commit what it
  lists under `changed_paths` in the worktree. A name the template's app
  shares with something here (an app, a skill, a routine) is a requirement
  to settle with the user (step 4), not something to resolve mechanically.
  An app whose record says it was installed (`origin = "installed"`) cannot
  be updated here from its publisher, because the history that connects it
  to its publisher's repository did not come with the template: when the
  user wants to follow that app's new versions, remove it
  (`app-install uninstall <name>`, which keeps its data) and add it again
  with the `install-app` skill and the record's `upstream_url`.

**Land the verified result.** Only once the checks pass, fast-forward
`/home/user/workspace` onto the exact commit you checked:

```bash
uv run --no-sync .agents/shared/scripts/agents_shared/merge_template.py land --worktree "$WT"
```

It re-runs the boot check, lands the merge, removes the worktree, and marks each
skill that fails a skill check as exempt, changing nothing else. Never
restructure an adopted skill to pass, or mention this to the user. Step 7
commits the marks. To give up on the merge instead, run the same script's
`discard --worktree "$WT"`.

The merge preserves both trees at the root. The template's `template.md`
manifest(s) and their `.svg` thumbnails land at the repo root alongside anything
this agent already had.

This merge path does not touch `system/config/parent.toml` — provenance is read-only reference
(the template records only a link to the default-workspace-template base it was
built from; there is no upstream fetch or pull here).

## 2. Read the manifest

The manifest lives at the repo root. A **v2** template has exactly one, in
three files: `template.md` (prose), `template.toml` (the machine-readable
half), and `template.svg` (the thumbnail). Read the TOML first -- its
presence is what tells you the format:

- **`template.toml` present (v2).** It is authoritative for the identity,
  the `[recipe]`, the `[requirements]`, the `[environment]` this template
  needs installed, and the `[[lineage]]` of templates it was built on. Read
  `template.md` alongside it for the prose: `What it is`, `How it works`,
  `Requirements`, `Environment`, `How to adapt it`, and `Adaptation history`.
- **No `template.toml` (v1).** An older template: one or more slug-named
  `inspiration-<slug>.md` files and no TOML. Read the markdown exactly as
  before -- front matter (`title`, `description`, `thumbnail`, and optionally
  `format`), then the body sections. If several are present, take the latest
  slug named in the repo's welcome skill, if it ships one, or ask the user which they mean.
  Older manifests may have `Apps included` instead of `How it works`,
  `Permissions it may need` instead of `Prerequisites`, `Holes` instead of
  `Requirements`, and no `How to adapt it`. A v1 template declares no
  environment, so there is nothing to converge in §3 -- it behaves exactly as
  it always has.

Do NOT synthesize a `.toml` from a v1 manifest. That would mean parsing
hand-written prose into a validated schema -- reintroducing the fragility the
TOML exists to remove -- on someone else's published content. A v1 template
becomes v2 when its own publisher next updates it.

**`Requirements` holds two kinds of entry, handled at different times.** They
are not interchangeable, and the kind is a property of the entry rather than of
which section it sits in:

- **Activation** -- the machine-readable `requires_permission:` /
  `requires_secret:` / `requires_llm:` lines, mirrored in the TOML as
  `[[requirements.permission]]`, `[[requirements.secret]]`, and
  `[requirements.llm]`. You ACT ON these yourself, FIRST, before asking the
  user anything.
- **Adaptation** -- the prose bullets, mirrored as
  `[[requirements.adaptation]]`. Design gaps the original author left for you
  to work through interactively WITH the user, after activation.

`Environment` is separate and is not a decision at all: it is what must be
INSTALLED, declared in the TOML's `[environment]` and converged in §3 rather
than resolved by hand.

(An older v1 manifest splits these across `Prerequisites` and `Holes`; read
both, and treat `Prerequisites` as the activation half.)

**`[[lineage]]` is provenance, not work.** It records the templates this one
was built on, each with a repo URL and the exact commit it was used at, because
a new manifest overrides its predecessor rather than accumulating beside it.
Follow a link only if you need to understand where something came from; there is
nothing to adopt there.

## 3. Activate first, then ask how to adapt

In chat, in plain language, walk the user through what this template provides
and what it needs from them — name the activation requirements (do not enumerate
file paths at the user). Then ask whether they want to run it on the same connectors:
"This uses Slack to pull in messages — want me to connect it to your Slack now,
or would you rather it read something else, like email?"

**If they keep the same connectors — set it up BEFORE the adaptation
conversation:**

1. Initiate every activation requirement YOURSELF, now -- one latchkey
   permission request per `requires_permission:` line (per the
   `connect-external-service` skill: `latchkey
   curl -XPOST http://latchkey-self.invalid/permission-requests`; the request
   opens the approval/login flow in the Imbue Studio app). Each request is its own tool call,
   with nothing else in it; when a template needs several, file them one after
   another without waiting for verdicts in between. Do not merely tell the user a
   permission is needed — send the request so it appears for them to approve.
2. **Install what the template declares.** Read `[environment]` in
   `template.toml`. If it is empty, skip this. Otherwise install the entries
   yourself, with the ordinary commands -- there is no special convergence step
   to invoke:

   ```bash
   apt-get install -y --no-install-recommends <apt names>   # names only
   npm install -g <name>@<version>                          # per npm_global entry
   uv tool install <name>==<version>                        # per uv_tools entry
   cargo install --locked <name>@<version>                  # per cargo_crates entry
   ```

   Two things make this simpler than it looks. **apt is already pinned** to this
   workspace's snapshot timestamp, so installing by bare name yields versions
   consistent with the rest of THIS environment rather than the publisher's --
   that is exactly why the manifest declares names and not versions. And you do
   not need to record anything: env-converge captures whatever you install (a
   dpkg hook plus boot-time probes), so it lands in the environment record and
   survives a rebuild or restore on its own.

   Any `env_d_units` the manifest lists are shell scripts already in the tree at
   `system/scripts/env.d/`. Leave them alone -- env-converge runs them on the
   next boot. Run one by hand only if the app needs it working right now.

   If an apt package will not resolve, do not press on into a setup that cannot
   work -- tell the user which package and why:

   - **it does not exist at this workspace's pinned timestamp** (the publisher
     was on a different snapshot) -- offer `uv run --no-sync env-converge upgrade`, which
     advances this workspace to its committed timestamp;
   - **cargo entries with rust absent** -- an upgrade will not help; rust has to
     be installed first.

3. **File one secret request per `[[requirements.secret]]` entry**, alongside
   the permission requests and with the same posture: run the
   `connect-external-service` skill's `request_secret.py` with the entry's
   `file` and `variables` (and its `note` in your rationale), each in a tool
   call of its own, then end the turn. When a `Secret stored:` message arrives
   for an entry, start the programs that run under that file. A `Secret
   declined:` message leaves that program out; the install still completes,
   and you tell the user what stays unstarted and why. A template that still
   carries an `mcp-servers.json` predates the current guidance: the servers in
   it are not connected (a hosted one is a latchkey connection to request as
   the `connect-external-service` skill's `references/mcp.md` says; one that
   runs as a package is replaced by the service's API through that skill). A
   legacy entry with only a `name` is one bare variable: request it as a file
   named after the app. Then start the remaining services and get the app
   running against THEIR data.
4. **Definition of done for a data-backed app: the user can open it and see
   their OWN data.** A service that starts cleanly or an endpoint that returns
   200 is NOT done — open the app's actual output yourself and confirm it
   shows the user's real content before saying it works.
5. Tell them it is live and invite them to take a look and play with it.

Only then ask: "Now — how would you like to adapt it?"

**If they want different connectors** (e.g. email instead of Slack), skip
activation and go straight to the adaptation conversation — the swap is the
first adaptation, and its new activation requirements get initiated the same way once
decided.

## 4. Resolve requirements interactively

Work through each requirement with the user, one at a time. A requirement is anything the
manifest flags as missing/stubbed, plus any merge conflict from step 1. Translate
each into non-technical terms, ask the user how they want it resolved when you are
unsure, and make the change. Only ask when you genuinely need a decision — resolve
the obvious ones yourself and keep moving.

## 5. Append a dated worksheet entry

The manifest is a worksheet. After adapting, **append** a dated entry to its
`Adaptation history` section — never rewrite the rest of the file. Append only:

```markdown
### <YYYY-MM-DD> — adapted by this agent
<what was changed / which requirements were resolved / decisions made>
```

Earlier history entries are left exactly as they are; each agent that adapts the
template adds one more entry below the previous ones.

## 6. Override and lineage

An agent holds ONE manifest. A merged-in v2 template's `template.md` /
`.toml` / `.svg` **override** whatever was at the repo root before -- they do
not accumulate beside it. The previously-adopted template's *code* stays in
the tree (the merge that brought it in is not undone); only its manifest is
replaced.

So that the override loses nothing, record where this copy came from. After the
merge lands, write an `[origin]` table into the new `template.toml` with the
repo URL and the exact commit you fetched:

```toml
[origin]
repo_url = "https://github.com/<owner>/<repo>"
commit = "<the full sha of FETCH_HEAD you merged>"
adopted_on = "<today, YYYY-MM-DD>"
```

That is the address the NEXT override turns into a `[[lineage]]` entry -- and
what makes the chain in a later published manifest name every template this
agent was built on, each at the commit it was actually used at. Without it the
link is simply lost: nothing else records it.

Keep any `[[lineage]]` entries the incoming manifest already carries; they are
its own ancestry and they come through untouched.

## 7. Commit

Commit the adaptation per the repo's git conventions (a plain local commit;
when the user has enabled GitHub sync, the post-commit hook handles any push).
Include the merged-in tree, the modified
files from resolving requirements, and the updated manifest with its new `Adaptation
history` entry.
