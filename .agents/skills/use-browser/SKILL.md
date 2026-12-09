---
name: use-browser
description: Drives the workspace's shared Chromium browser directly, one command at a time, from the shell, in the same chat. Use when something on the web needs a real browser the user can watch or take over (logging in somewhere, filling a form, clicking through a flow, reading a page that needs interaction). For reaching a service on the user's behalf, connect-external-service comes first and decides whether a browser is the way.
metadata:
  author: imbue
---

# Driving the browser

Two commands, and the split matters:

- **`browser`** *owns* the browser: start it, list it, hand it to the human,
  give it back. Run it from the repo root via `uv run --no-sync`.
- **`playwright-cli`** *drives* it: look at the page, click, type, scroll.

```bash
uv run --no-sync browser new
  -> started browser browser-1
     drive it:  playwright-cli -s=browser-1 attach --cdp=http://127.0.0.1:8083/browser-1/<token>
     then:      playwright-cli -s=browser-1 <command>
```

Run that `attach` line once. After that it is plain `playwright-cli -s=browser-1 <command>`.
The `-s=` name is your session's **slug**.

**`playwright-cli --help` is the command reference.** It ships with the pinned
version, so it is always correct, and this skill does not restate it. This
skill covers what `--help` cannot know: who owns the browser, what the human
can do to it underneath you, and the ways this goes wrong in practice.
Everything here is deterministic and needs no API key.

## Standing instructions

- **When a `playwright-cli` command fails, run `uv run --no-sync browser ls`;
  do not read the error.** `playwright-cli` exits 1 for every failure: a
  revoked lease, a crashed browser and a stale ref look identical, and a
  refused command may report `Execution context was destroyed` or time out
  after 30s. Only `ls` tells them apart.
- **The human always wins.** When they take control, or you hand it to them,
  stop, tell the user, and end your turn; do not retry. Never `--reclaim` a
  Screen a human is holding on your own initiative: end your turn and ask. A
  bare "keep going" from the user counts as confirmation.
- **Never try to solve a CAPTCHA, a "verify you're human", a 2FA code you do
  not have, or a login needing the user's own credentials.** You will fail and
  may get the account flagged. Hand it off ("Handing off to a human").
- **Re-snapshot after anything that changes the page.** Refs survive DOM
  mutation, so a stale ref can silently resolve to a *different* element rather
  than erroring.
- **Never conclude a scrollable list is complete** because `find` or `snapshot`
  came up empty.
- **The fleet owns the browser's lifecycle.** Do not run `playwright-cli close`,
  `attach` a second time, `close-all`, `kill-all` or `delete-data`, and do not
  `detach` a session another agent may be driving (`browser-1`, the slug the
  attach line gives every agent). Detaching a session only you use (one a
  script attached under its own slug, or yours after a recovery) is how it
  ends; `driven_browser` does it for you. `browser close <name>` deletes the
  profile, every login with it: use it only when the user asks for a fresh
  browser.
- **Never re-attach a slug whose session died.** Your session dies with the
  browser: after a crash, a stop or the Screen ending, attach the line `new`
  prints under a new slug (`-s=browser-1b`), never the old one, which hangs
  rather than erroring, the one failure you cannot recover from.
- **Drive the browser yourself, in this chat.** A `launch-task` sub-agent could
  reach it, but the browser and the Screen belong to this chat: the user
  watches and takes over here. A sub-agent that needs something from the web
  tells you, and you do the browsing.
- **Your output is here, in the CLI.** The browser's window is viewer only:
  read and relay what the commands print, and never tell the user to "check the
  window" for results.

## Contents

- Starting the browser
- The loop
- Fleet commands
- Ownership and the lease
- When a command fails
- Handing off to a human
- Showing the user the browser
- Exit codes

## Starting the browser

The browser is one Chromium (`browser-1`, shown as "Browser" in the workspace
UI) running on the **Screen**, the workspace's one streamed Linux desktop (the
`use-screen` skill). It shares that desktop with everything else the user runs
there: a terminal, another program, a second Chromium window the user opened.
`new` prints its **name** and the attach line: it starts the browser the first
time (starting the Screen too when it is down), and after that answers the same
browser, starting it again if it was stopped. The browser is addressed by name
everywhere, and cannot be renamed.

- `new` returns as soon as the browser is registered; **the Screen and Chromium
  may still be starting**. If the attach line says so, wait a few seconds and
  run `ls`.
- `new` also opens the Screen's window on the user's desktop, **minimized**: it
  waits in their taskbar until they click it or you show it. That is right
  while you browse on your own. **The browser does not stop when the user
  closes that window**: the Screen never stops for emptiness, and Chromium runs
  until the user quits it from inside, something stops it (`POST
  /browsers/browser-1/stop` on the Screen service), or the Screen is quit.
  Never close the user's window yourself.
- **The browser persists across a workspace restart**: tabs, their order, and
  cookies and logins come back, so a site you logged into earlier is probably
  still logged in. Right after a restart the Screen may still be starting:
  `ls` works, and driving may need a few seconds.
- `new my-browser` asks for a second, named browser. The fleet is capped at one
  Chromium (a second is more memory than a small workspace can afford) and
  answers `1/1 browsers open -- close one first`. Do not do this.

A script that drives the browser (a scheduled sync, a batch job) does not run
`attach` itself: before you write one, read `references/from-a-script.md`.

## The loop

1. `playwright-cli -s=<name> snapshot` (or `find "text"`): see what is on the page.
2. Decide what you want.
3. Act: `click <ref>`, `fill <ref> "text"`, `press Enter`, `hover <ref>`, `mousewheel 0 800`...
4. Look again. Repeat.

Refs (`e12`) come from the latest snapshot.

Default to `snapshot` and `find`: text, cheap, and they give refs you can act
on. `snapshot` prints the whole tree inline (5-15k tokens on a real page), so
prefer `find "text"` to locate something, `eval` to read one value, and
`snapshot --filename=/tmp/page.yml` when you truly need the tree. The snapshot
that comes back after each command is a file link and costs nothing. Before you
take a screenshot, read `references/screenshots.md`.

When a list scrolls, or a scroll seems to do nothing, read
`references/long-lists.md` before you count, search, or scroll again.

```bash
uv run --no-sync browser new                           # prints the attach line: run it once
playwright-cli -s=browser-1 goto https://example.com
playwright-cli -s=browser-1 find "More information"    # cheaper than a full snapshot
playwright-cli -s=browser-1 click e14
playwright-cli -s=browser-1 goto https://news.ycombinator.com
playwright-cli -s=browser-1 fill e3 "browser automation" --submit   # search and submit with the keyboard
```

**Tabs**: `playwright-cli tab-list` / `tab-new` / `tab-select` / `tab-close`,
within the browser. The fleet's `ls --include-tabs` shows the same tabs in the
same order. A page's pop-up (a "Sign in with ..." button) opens as a tab of the
same window.

## Fleet commands

```bash
uv run --no-sync browser ls                      # the browser: name, who holds it, tabs
uv run --no-sync browser ls --include-tabs       # every tab
uv run --no-sync browser new                     # the browser (started if stopped); prints its name + attach line
uv run --no-sync browser close <name>            # rarely: end it AND DELETE its profile (logins)
uv run --no-sync browser acquire <name>          # reserve it (reprints the attach line)
uv run --no-sync browser acquire <name> --reclaim   # take back from a human -- only if they said so
uv run --no-sync browser release <name>          # hand it back (alias: unlock)
uv run --no-sync browser handoff <name> "reason" # give it to the human (alias: request-human)
```

`ls` shows who controls the Screen the browser runs on (`you`, `agent <name>`,
`human (took control)`, `human (driving the Screen)`, or `free`), the
browser's lifecycle when it is not up (`starting`, `stopped`, `crashed`), its
tab count, and its active URL. For a single tab use `playwright-cli
tab-close`, never `browser close`.

## Ownership and the lease

Owning the browser means holding the **Screen's control lease**: one
controller at a time, human or agent, for the whole desktop. `acquire` on the
browser and `screen control acquire` are the same thing, and a human taking
control of the Screen (from its window's strip) takes the browser with it. The
moment they do, your very next command is refused.

- **You auto-acquire and hold a sticky lease.** Your first command takes a free
  Screen; no manual `acquire` is needed for normal driving. Running `acquire`
  before a long stretch of driving is still worth it, since the fleet's exit
  codes say what is wrong where `playwright-cli`'s cannot.
- **The lease goes idle after about 60s with no commands.** Holding the
  connection open is not enough; only commands count. Coming back after a
  pause, carry on; if it expired, `acquire` again.
- **Release when the browser leaves your active work** (`release <name>`): the
  task finished, or the user told you to stop. Control returns to the human at
  once rather than after the idle timeout.
- **When the human takes over**, your next command fails. You are queued to
  resume first and will be messaged. On resume, take a fresh `snapshot`: the
  page changed, and the Screen may have been resized while they held it, so
  every ref is stale.
- **A human merely using the Screen holds it too.** Someone typing into a
  terminal there is its controller (`human (driving the Screen)` in `ls`); you
  queue behind them and are messaged when the Screen frees.
- **Agents never preempt each other.** `acquire` on a Screen another agent
  holds queues you, and you are messaged when it frees.

## When a command fails

Run `uv run --no-sync browser ls`. If it says a human or another agent holds
the Screen, follow "Ownership and the lease"; if it says `starting`, wait a few
seconds and retry. If it says `crashed`, `stopped` or `no browser yet`, or
shows nothing wrong while your commands still fail or hang, read
`references/recovery.md` and follow the case that matches.

## Handing off to a human

When a CAPTCHA, a 2FA code, or a login that needs the user's own credentials
blocks you:

```bash
uv run --no-sync browser handoff browser-1 "solve the CAPTCHA on the sign-in page"
```

`handoff` puts you at the **front** of the resume queue and hands the Screen to
the human pinned: no other agent can take it until they give it back. Their
first input claims it, and their "Give control back", or leaving, hands it to
you. It brings the Screen's window up in front of them with Chromium raised. In
the **same turn**, tell the user exactly what to do and on which page, then
**end your turn**. You are woken first when they hand it back: re-`snapshot` to
confirm the challenge cleared, then carry on.

## Showing the user the browser

The Screen streams to a window on the desktop of whoever is watching your chat,
and Chromium's window on it follows whatever tab you are acting on. `new` and
`acquire` open that window minimized, when the shell can tell which screen
asked; `handoff` opens it in front. To put it in front of the user at any other
time (they asked to see the browser, or should watch what you do):

```bash
uv run --no-sync screen open --show
uv run --no-sync screen activate <chromium window id>   # from `screen windows`, if something covers it
```

That restores and raises the window, or opens one if there is none. It changes
what the user is looking at the moment it returns, so run it when you want
them to look, and never tell them to open a window you can show them (the
`manage-desktop` skill has the rest of `workspace-layout`).

## Exit codes

These are the **fleet's** exit codes. `playwright-cli`'s are not this granular
(see the first standing instruction).

| Code | Meaning | What to do |
|---|---|---|
| `0` | ok | Carry on. |
| `1` | error | Read the message. |
| `2` | preempted (the human took control, or you ran `handoff`) | **Stop and end your turn.** You'll be messaged to resume; re-`snapshot` first. |
| `3` | busy (another agent holds the Screen, or the Screen / Chromium is still starting) | Wait a few seconds and retry; for another agent, you are queued and will be messaged. |
| `4` | timed out waiting for another agent | Try later. |
| `64` | usage (no chat id: `MINDS_CHAT_ID` and `MNGR_AGENT_ID` both unset / bad arguments / invalid name) | Run from inside an agent shell; fix the command. |
| `69` | no service (can't reach the Screen service) | The service isn't running: report it; don't blindly retry. |
