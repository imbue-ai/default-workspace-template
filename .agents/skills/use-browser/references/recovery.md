# When the browser or your session is gone

Each case below is named for what `uv run --no-sync browser ls` shows after a
`playwright-cli` command failed or hung. Your slug is the `-s=` name you
attached under.

## Contents

- The browser crashed
- The browser was closed or stopped
- The Screen ended
- `ls` shows nothing wrong

## The browser crashed

Chromium was killed (out of memory, say). From your side it looks like your
connection simply dying, a generic disconnect, not a crash; `ls` says
`crashed`. Run `new`: it starts the same browser again on its profile and tabs
and prints a fresh attach line.

Do not re-attach under the old `-s` name. Your `playwright-cli` session for it
is dead too: a session whose socket drops never rebinds, and every command on
it then **hangs with empty output**. Attach under a new slug
(`playwright-cli -s=browser-1b attach --cdp=...`) and drive with that slug from
then on.

## The browser was closed or stopped

The same as a crash: the connection dies, `ls` says `stopped` (or `no browser
yet` once it was closed), and you start over with `new` and a fresh slug.

## The Screen ended

The user quit it, or memory pressure shed its stack. Chromium goes with it and
`ls` says `stopped`. `new` starts the Screen and the browser again, on the
saved tabs; attach under a fresh slug.

## `ls` shows nothing wrong

The Screen ends a session nothing is using: one that has sent no command for
30 minutes while you do not hold the browser (the lease itself goes idle after
about 60 seconds), or one whose token a later attach replaced (yours, or a
script's run as you). Your next command on it fails while `ls` shows nothing
wrong. Run `acquire <name>` and attach again under a new slug with the line it
prints.
