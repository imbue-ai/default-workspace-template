# Driving the browser from a script

A script that drives the browser (a sync that runs on a schedule, a batch job)
uses the `driven_browser` block from the Screen package instead of running
`attach` itself, and runs under `uv run --no-sync python` so the package is
importable:

```python
from screen.browser_session import driven_browser

with driven_browser(purpose="plaud-sync") as browser:
    browser.run("goto", "https://example.com")
    title = browser.run("eval", "() => document.title", "--raw")
```

It reserves the browser, attaches a session under a name only this run uses,
and on the way out (the body finishing or raising, a command's own timeout
included) detaches that session and gives the browser back. The browser keeps
running.

- A browser it cannot reserve raises `BrowserUnavailableError`, whose `status`
  says why: `busy_human`, `busy_agent`, `starting`, `stopped` or `crashed`, or
  `404` when there is no browser yet (start one with `new`). A `busy_*` refusal
  also queues the run's agent, as `acquire` does: it is handed the browser and
  messaged once it frees.
- A Screen service that does not answer raises `ScreenServiceUnreachableError`.
- Both come from `screen.errors`.

Every `attach` starts a `playwright-cli` daemon that outlives the command, a
few hundred MB each, and only `detach` ends it. A script killed before it
detaches (by hand, or by a routine's time limit, which signals the run's
processes) leaves its daemon running, with or without the block. The Screen
ends such a session within a minute of another attach replacing its token, or
after 30 minutes unused while its agent does not hold the browser, but until
then it holds that memory for nothing.
