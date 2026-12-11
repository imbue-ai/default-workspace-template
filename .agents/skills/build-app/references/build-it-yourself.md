# Building the real app yourself

For a build with no worker: a design-first sketch the user said yes to, or a
worker's build you took over. The goal is a *usable* app the user can try, not
a hardened one.

## Build it

Build the routes, the storage and the data the page calls, to the contract
when there is one. The page already calls them, and the sketch's script goes
on answering it until that script is deleted, so the sketch the user sees
keeps working while you build.

- Before you add a route, read `.agents/shared/references/apps/api-schema.md`:
  each owes the app's API document a docstring and a route-table entry ("The
  app describes its own API"). A visiting agent
  (`.agents/shared/references/visiting-agents.md`) learns the app from that
  document.
- `.agents/shared/references/apps/code.md` has the other rules: state under
  `DATA_DIR`, the content-security policy, a "view raw" control on derived
  data, using another app, running a skill, calling a model.
- `.agents/shared/references/apps/manifest.md` says when an app that works
  between requests needs `stop_when_no_windows = false`, what goes in the
  app's directory, what is recorded as a reference, and how it runs.
- Wire every control still marked `data-not-built` to a route, or take it off
  the page: a control the real app shows does what it says.

**Real means its real data.** An app whose page is still answered by the
sketch's script, or shows `sample.json`, is not done until it reads the real
source, however real its routes are.

While you build after a design-first yes, the sketch's window shows the app
being finalized (`mock_frame.py finalizing`). Never put the app back in a
frame, or open it, while some of it works and some does not.

## Verify, then show

A worker's build you took over goes real with `app_build.py go-real`, as
`leading-the-build.md` (beside this file, "Going real") says. After a
design-first yes, delete the sketch's two scripts (and its copy of the user's
data, if it has one) and commit, take the sketch's frame down, then restart
the app, check that its page loads cleanly on the real routes, and open its
window beside the chat:

```bash
ASSETS=system/apps/<package>/src/<package>/assets
git rm -q $ASSETS/sketch.js $ASSETS/sketch_routes.js && rm -rf $ASSETS/sketch-data
uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py down --app <name>
uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --restart --marker "<text on the page>" --loads-cleanly --screenshot /tmp/app.png --open
```

- A wrapped server has no sketch's scripts and no frame: leave out all but
  the last call, and check it without `--loads-cleanly`, which holds a page
  of the app's own to the routes it calls.
- `.agents/shared/references/apps/verify.md` has the last call's other
  forms (an app already on screen is refreshed, not opened), the manual
  checks, and the window commands after a check done another way. Always
  refresh after a change, so the user sees it.
- For a symptom in the window (stuck on the loading page, broken WebSockets),
  read `.agents/shared/references/apps/gotchas.md`.

Skip the window only for an app with no UI (a JSON API, a webhook receiver).
Commit, then go on to SKILL.md's step 7.
