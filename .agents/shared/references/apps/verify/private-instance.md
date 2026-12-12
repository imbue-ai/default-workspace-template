# A private instance of an app

Code the workspace is not serving yet is checked on a private instance: one
call boots the app from a checkout on a free port, over a scratch copy of the
app's live data, with no window and nothing registered, and prints the
instance's URL.

```bash
PREVIEW=.agents/skills/update-app/python/update_app_skill/preview_app.py
URL=$(uv run --no-sync $PREVIEW up --app <name> --worktree . --private)
curl -s -w ' [%{http_code}]\n' "$URL/api/..."       # drive it: curl, or Playwright at "$URL"
uv run --no-sync $PREVIEW refresh --app <name>      # after a further edit: restarts it on the same port
uv run --no-sync $PREVIEW down --app <name>         # when you are finished
```

- Run all three from the root of the checkout whose code you are checking;
  `--worktree .` names it.
- `up` and `refresh` return once the instance answers its health path, so the
  next command needs no retry and no sleep. `up` takes a few seconds: it syncs
  the app's venv in that checkout first (a user-built app's own, which a
  worker's worktree starts with empty) and then boots it. `refresh` takes about
  two.
- The instance writes to its copy, which `down` deletes, so a check may add,
  change and remove records freely. Calls the app makes to anything outside
  the workspace are real.
- `down` is how an instance is stopped. Never start the app's program yourself
  on a spare port, and never stop a process by name (`pkill -f`, `killall`,
  `fuser -k`): the live app, and a command that is waiting on your work, carry
  the app's name on their command lines, so a pattern that matches your copy
  matches them too.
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
