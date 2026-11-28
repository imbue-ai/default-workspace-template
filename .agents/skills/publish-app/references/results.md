# When a publish step does not go straight through

What to do when a step of a publish meets something other than the expected
result: an app that cannot be published, what an earlier attempt left behind,
a worker that reports it is stuck, each other `result` of
`app-install publish assemble`, `push` and `record`, and a publish the user
calls off. Its last section is how a published app is made public. Step
numbers are SKILL.md's.

## Contents

- An app that cannot be published
- A publish that was pushed and never finished
- A worker an earlier attempt left
- When the worker is stuck
- When assembling stops
- When the user calls it off
- After a push
- When the push stops
- When recording stops
- Making a published app public

## An app that cannot be published

- `installed` in `app-install list`: someone else's app, unchanged. There is
  nothing of the user's to publish; give them the address it came from
  (`upstream_url`) to pass on instead.
- Not listed: it is not an app with a record (a built-in app, or one built
  before apps kept everything in their directory). Say it cannot be published
  on its own; `update-self` converts an older app.

## A publish that was pushed and never finished

`data/.state/app_install/publish/<name>.json` is what an earlier attempt left
between its steps.

- `is_commit_pushed` is `true`: that version is ALREADY ON GITHUB and only its
  record (and perhaps its tag) is missing. Do not start over, and do not
  remove the worker or its branch `mngr/<slug>`: that branch holds the
  published version's own changes to the app, and step 8 merges it. Go
  straight to step 7, which sends only what is still missing, then step 8.
- `is_commit_pushed` is `false`: a tree that was assembled and never pushed.
  Nothing has left the workspace, and starting over replaces it.

## A worker an earlier attempt left

If an earlier attempt left a worker or branch named `<slug>`, remove it
before dispatching a new one:

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py destroy --name <slug>
git branch -D mngr/<slug>
rm -rf data/.tasks/launch-task/<slug>
```

Never do that for a version that was pushed and not recorded (the section
above): you are not at the dispatch step at all.

## When the worker is stuck

A `stuck` report quotes what stopped the worker. Nothing was published, and
the workspace's copy of the app is as it was: the worker's branch is not
merged.

- **The app needs an app SDK that is not released yet.** An app built here
  runs on the workspace's own app SDK, and a published one has to run on a
  released one. The worker found none the app's tests pass on. The app works
  and cannot be shared yet. Tell the user that in their terms (it is built on
  a part of Imbue Studio that is newer than the last release, so sharing it
  has to wait for the next one), and that nothing was published.
- **The app came from someone else and has no license.** The app was
  installed from another repository and changed here, and that repository
  never said on what terms it was shared. Tell the user it cannot be
  published until whoever made it adds a license to theirs, and that
  bringing in that newer version (the `update-installed-app` skill) is what
  makes it publishable.
- **The app cannot take in a skill it needs**, or cannot do without something
  else that exists only in this workspace (the report names it). Decide with
  the user whether the app is worth publishing without it ("Which skills" in
  `skills-the-app-needs.md`). If it is, tell the worker to leave it out and
  to take out of the app whatever needs it, and wait for its next report; if
  not, the app cannot be published as it is.
- **Anything else.** When the report shows a fix you can describe, send it to
  the worker as a message and wait for its next report. Otherwise tell the
  user plainly that nothing was published, and why.

When the publish stops at one of the first three, remove the worker as "When
the user calls it off" below does. When it stops at anything else, stop the
worker and leave it and its branch where they are, so that what went wrong
can still be read; the next attempt removes them ("A worker an earlier
attempt left" above):

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py stop --name <slug>
```

## When assembling stops

Nothing was published. Send the fix to the worker as a message, never make it
yourself, wait for its next report, and assemble again: only the commit you
assemble is what gets pushed.

- `secrets_found`: `findings` names each file, never the value. Have the
  worker remove the value from the app (a secret belongs in `data/.secrets/`,
  declared under `[[secrets]]`) or, when the file should not be published
  at all, add it to `[publish] exclude`; then assemble again. Tell the user in
  one plain sentence what was found and that it is being taken out. If the
  value was ever saved in the app's history, tell them it is still in the
  app's private dev repository, when it has one, and that a real key should
  be replaced with a new one.
- `outside_skills_found`: `uses` names each line of the app that still names
  a skill of this workspace the app does not carry
  (`.agents/skills/<skill>/...`, `data/.skills/<skill>/...`). Read "Which
  skills" and "A skill something else uses too" in
  `skills-the-app-needs.md`, decide what becomes of the skill, and have the
  worker take it in or take the line out. A skill the app takes in changes
  what the user agreed to at the scope gate, so step 6 of SKILL.md stops and
  tells them before anything is pushed.
- `lock_check_failed`: `detail` says which of two it is.
  - **The lock is not what the project calls for.** Have the worker make it
    again in the app's directory (`uv lock`) and commit it.
  - **The app depends on code no other workspace has**: a path under
    `[tool.uv.sources]` in its `pyproject.toml` that the template does not
    ship (another app the user built, a skill's package, a library the user
    added), or one that leaves the workspace. Have the worker redo "Have the
    app depend on the released SDK" in its guide, which takes a skill in or
    drops what the app does not import. If the app cannot do without it,
    stop, and tell the user the app cannot be published until that is
    changed.

  A path to a library or built-in app every workspace has is not a failure:
  the app is published as one that runs only inside Imbue Studio, and
  `workspace_packages` in an `assembled` result names each.
- `refused`: `detail` says why (no `LICENSE` file, no version in the
  manifest, a version not newer than the last published, a manifest that
  fails its check). Have the worker fix it.

## When the user calls it off

Before the push, calling the publish off leaves nothing on GitHub. Destroy the
worker and its branch, without merging it, so the workspace's copy of the app
stays as it was:

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py destroy --name <slug>
git worktree prune
git branch -D "mngr/<slug>"
rm -rf data/.tasks/launch-task/<slug>
```

`-D` because git refuses `-d` for a branch that was never merged.

## After a push

`pushed` means the version is on GitHub. On a first publish the push created
the repository (`is_private` says whether it is private), closed its issues,
wiki, projects, discussions and outside pull requests, and gave it the topic
`imbue-studio-app`. Before step 8:

- **Check `is_tag_pushed`.** When it is false the version has no tag, and
  whoever installs or updates the app is given the highest tag, so they would
  keep getting the version before this one. Run the push again now (it sends
  only the tag), because step 8 ends the publish and nothing sends the tag
  after it.
- **If the tag still does not go**, or `problems` says the repository already
  has that tag (someone made it on GitHub, and it is never moved), stop and
  tell the user, and run step 7 and step 8 once it is sorted out.
- **Every other entry of `problems`** is a follow-up to mention (a setting
  that did not take), not a failed publish.

## When the push stops

- `name_taken`: the account already has a repository of that name. Nothing
  was published. Go back to the scope gate for the name alone: agree another
  with the user, have the worker point the README's links at it, run step 5
  again, and push with the new `--repo-name`.
- `push_refused`: the published repository holds changes this workspace did
  not make (someone edited it on GitHub, or another workspace publishes the
  same app). Nothing was pushed. Stop and tell the user; never try to
  overwrite it.
- `not_assembled`: run step 5 first.
- `refused`: `detail` says why, with what to do when the cause is known (the
  push permission is missing: request it again as `github-access.md` says,
  then run the push again). Run it again once the cause is fixed: a
  repository that was created is not created twice, and a version that
  reached the repository is not pushed twice.
  One refusal is not run again: a repository that was created and that
  GitHub did not confirm as private (or public) when that was asked for.
  Nothing was pushed to it. Stop, give the user its address, and ask them to
  check it and delete it on GitHub before anything else.

## When recording stops

The app is published whatever `publish record` answers, so never push again.

- The step was interrupted, or `problems` say the record was not saved: run
  `uv run --no-sync app-install publish record <name>` again.
- `not_assembled` after a run that answered `recorded`: there is nothing left
  to record (`app-install list` shows the app's `published_version`).

## Making a published app public

A published app's repository is private unless the user chose public when it
was first published. Making it public later needs no new version: everything
in the repository went through the secret scan before it was pushed.

```bash
uv run --no-sync app-install publish visibility <name>
```

says who can see it (`is_private`), as this workspace last set it: it reads
the app's record and asks GitHub nothing, so it does not know of a change the
user made on GitHub themselves. `is_private` is `null` for an app published
before the record kept this: say you cannot tell, and that the repository's
page on GitHub shows it.

To make it public:

1. Do it only on a request that says so in words that mean everyone ("make
   it public", "open source it", "let anyone install it"). That request is
   the go-ahead: do not ask again. When the words could mean something less
   (sharing with a few people is an invitation on GitHub, not a public
   repository), ask which they mean, and end your turn.
2. Run `uv run --no-sync app-install publish visibility <name> --make-public`.
   `is_changed` is true when this made it public. On `refused`, `detail` says
   why: an app that was never published has no repository to make public,
   and a missing GitHub permission is requested as "Asking for the access" in
   `github-access.md` says. `problems` names a record that was not saved:
   the repository IS public, so run the command again, which only saves it.
3. Tell the user it is public now, at the same address: anyone can see and
   install it, under the MIT license. They can make it private again
   themselves on GitHub, though copies people took by then stay out there.
