# Building the real app yourself

For a build with no worker: a design-first sketch the user said yes to, or a
worker's build you have to finish. The goal is a *usable* app the user can
try, not a hardened one.

## Build it

Replace the mock with real routes, storage and data, to the contract when
there is one.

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
- Remove every `data-not-built` marker: a control the real app shows does
  what it says.

**Real means its real data.** An app showing `sample.json` or made-up records
is not done until it reads the real source, however real its routes are.

While you build after a design-first yes, the sketch's window shows the app
being finalized (`mock_frame.py finalizing`), and nothing of the half-built
app is on screen. Never put it back in a frame, or open it, while some of it
works and some does not.

## Verify, then show

Take the sketch's frame down, then restart the app, check and render its
page, and open its window beside the chat:

```bash
uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py down --app <name>
uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --restart --marker "<expected-heading-or-text>" --screenshot /tmp/app.png --open
```

- With no frame up (a wrapped server), the first call does nothing.
- `.agents/shared/references/apps/verify.md` has the second call's other
  forms (an app already on screen is refreshed, not opened), the manual
  checks, and the window commands after a check done another way. Always
  refresh after a change, so the user sees it.
- For a symptom in the window (stuck on the loading page, broken WebSockets),
  read `.agents/shared/references/apps/gotchas.md`.

Skip the window only for an app with no UI (a JSON API, a webhook receiver).
Commit, then go on to SKILL.md's step 7.
