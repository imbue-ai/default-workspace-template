# A private instance of an app

Code the workspace is not serving yet is checked on a private instance: the
app booted from a checkout on a free port, over a scratch copy of the app's
live data, with no window and nothing registered.

## Contents

- One call: `check`
- An instance you drive yourself
- What holds for both

## One call: `check`

To call routes and read what they answer, one command boots the instance,
makes each call in turn, prints its status and body, and takes the instance
down:

```bash
PREVIEW=.agents/skills/update-app/python/update_app_skill/preview_app.py
uv run --no-sync $PREVIEW check --app <name> --worktree . \
    --call 'GET /api/items' \
    --call 'POST /api/items {"title": "Milk"}' \
    --call 'DELETE /api/items/{2.id}' \
    --call 'DELETE /api/items/no-such-item'
```

- A call is a method, a path and, for a call that sends one, a JSON body.
- `{2.id}` is the `id` field of what the second call answered, so a later call
  can act on what an earlier one made. A longer path reaches further in:
  `{1.items.0.id}`.
- A call the app refuses is printed with its status like any other. The
  command fails only when the instance does not boot, or a call cannot be made
  (written wrong, or naming a field no earlier call answered) or gets no answer.

## An instance you drive yourself

For anything else (a browser at the page, several rounds of edits), boot the
instance, use it, and take it down:

```bash
PREVIEW=.agents/skills/update-app/python/update_app_skill/preview_app.py
URL=$(uv run --no-sync $PREVIEW up --app <name> --worktree . --private)
curl -s -w ' [%{http_code}]\n' "$URL/api/..."       # drive it: curl, or Playwright at "$URL"
uv run --no-sync $PREVIEW refresh --app <name>      # after a further edit: restarts it on the same port
uv run --no-sync $PREVIEW down --app <name>         # when you are finished
```

`up` and `refresh` return once the instance answers its health path, so the
next command needs no retry and no sleep. `refresh` takes about two seconds.

## What holds for both

- Run the commands from the root of the checkout whose code you are checking;
  `--worktree .` names it.
- Booting takes a few seconds: it syncs the app's venv in that checkout first
  (a user-built app's own, which a worker's worktree starts with empty).
- The instance writes to its copy, which is deleted with it, so a check may
  add, change and remove records freely. Calls the app makes to anything
  outside the workspace are real.
- `check` and `down` are how an instance is stopped. Never start the app's
  program yourself on a spare port, and never stop a process by name
  (`pkill -f`, `killall`): the live app, and a command that is waiting on your
  work, carry the app's name on their command lines, so a pattern that matches
  your copy matches them too.
- The copy holds what the live app holds. To see a route answer records kept
  somewhere else (what a fetch wrote in your checkout), call the route in the
  app's own process, from the checkout's root, with nothing to start or stop:

  ```bash
  <PACKAGE_UPPER>_DATA_DIR=<that directory> uv run --no-sync --project system/apps/<package> python -c "
  from <package>.runner import app
  print(app.test_client().get('/api/...').get_json())"
  ```

A preview the user opens, sibling previews and the rules for the data copy are
in the `update-app` skill.
