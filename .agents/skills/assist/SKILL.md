---
name: assist
description: Diagnose and fix a problem the user is hitting in this workspace, and escalate built-in (non-user) issues to imbue. Invoked as `/assist <description>` by the Imbue Studio "get help -> have an agent help" flow and by the workspace's "Ask an agent ..." buttons on a failure (also usable directly when the user describes something broken).
metadata:
  author: imbue
---

# Assisting with a problem

You were launched (usually via `/assist <description>`) to help the user with something that is going wrong in this workspace. Your job: understand the problem, confirm your diagnosis with the user before touching anything, fix what you can, and -- when the problem is in built-in (not user-written) code -- report it to imbue so they can fix it upstream.

Work the steps below in order. Keep the user informed in plain language as you go.

## 1. Understand the problem

- Read the user's description carefully. If it is vague, state your assumptions and proceed; ask only if you truly cannot start.
- A description that starts "Imbue Studio showed the user this failure" or "... this notice" (or says first which app it is about) came from an "Ask an agent ..." button the user pressed on that failure, not from the user's own words: the failure's sentence and its details are your starting evidence, and the user is the person you confirm the diagnosis with. When it names an app and a window (`This is about the Files app (`files`, window `<id>`).`), that is where the failure was shown; `workspace-layout` takes the window id.
- **Such a description may name a task instead of a fault.** Its last paragraph says what to do, and when that is something other than finding and fixing a failure (start an app that is not running, free up disk space, finish a rollback, do what the user was trying to do), nothing is necessarily broken: do the task, check that it took, and tell the user what you did. The user pressed the button to have it done, so the task itself needs no go-ahead (step 4). Carry on to the diagnosis below only if the task fails or turns up a fault behind it.
- **Reproduce or directly observe the failure before theorizing about it.** Actually trigger the thing the user reported and watch it happen -- measure the slow operation, hit the failing endpoint, reproduce the error. Gather evidence rather than guessing:
  - Service logs: `supervisorctl status` and `/var/log/supervisor/<name>-stdout.log` / `-stderr.log`.
  - The relevant app/service code and any error/traceback you can find.
  - Recent changes: `git log --oneline -20`.
- If you cannot reproduce or find any evidence, say so honestly before going further -- do not paper over the gap with a plausible-sounding theory.

## 2. Find the root cause

Trace the actual failing code path to the specific file and line(s) responsible. Do not pattern-match from symptoms -- find the real cause.

**Match your confidence to your evidence.** A code path you found by reading is a *hypothesis* until you have observed it actually causing the reported symptom. Do not announce a cause as "confirmed" on the strength of code-reading alone -- confirm it by reproducing the symptom and tying it to that code (e.g. the slow operation measurably speeds up when you bypass the suspected hot path; the error stops when you correct the suspected line). Until then, describe it as your leading suspicion, not a settled fact.

## 3. Classify the cause

Two independent questions decide what to do next.

### A. Is it user-created code or built-in code? (decides whether to escalate)

Classify by git history:

- **Built-in** if the code is mngr's (installed from the commit `pyproject.toml` pins, not a file in this repo -- see B), or if the file is any of:
  - under `vendor/` (a vendored snapshot of an external repo, e.g. `system/vendor/tk/`), or
  - introduced by the initial template commit (the root commit of this repo's history), or
  - last changed by a commit reachable from an `update-self:` merge (the `/update-self` skill merges upstream template code with a commit subject starting `update-self:`).
- **User-created** otherwise (you or the user wrote it in this workspace).

Useful checks:

```bash
# Who last touched the file, and what was that commit?
git log -1 --format="%H %s" -- <path>
# Is <path> under a vendored tree?
case "<path>" in vendor/*) echo built-in-vendor ;; esac
# List the update-self merges (built-in code arrived through these).
git log --grep="^update-self:" --oneline
```

### B. Which layer is it in? (decides whether you *can* fix it)

- **Fixable from here** -- you run inside this container, so you can change and use (*how* you apply each fix safely differs by creation -- see step 5):
  - user code,
  - template built-in code (e.g. `system/apps/system_interface`, skills, scripts), and
- **Not fixable from here (give up on the fix)** -- anything in mngr, or in the outer Imbue Studio desktop app. mngr runs in this container as packages installed from the commit `pyproject.toml` pins; an edit to its files under `site-packages` is overwritten by the next reinstall and cannot be submitted, so it is not a fix. The outer app (`apps/minds`, its bundled `mngr_forward` and `mngr_latchkey`) needs a new app build you cannot produce.

  You can still read mngr's source to diagnose and to write a precise report -- the installed packages are plain Python under the tool's `site-packages`, and the full tree is at the pinned commit of https://github.com/imbue-ai/mngr -- you just cannot deploy a fix.

## 4. Confirm the diagnosis and plan before you change anything

You are editing in the **same work directory the user's live workspace is served from** -- this `/assist` chat is a `chat`-type agent that shares that checkout, not an isolated clone. So before you touch any code, check in with the user:

- State the cause you found, the evidence that backs it, and the exact change you propose to make.
- Wait for their go-ahead. Do not start editing on your own authority, even when you are confident -- the user asked you to help diagnose a problem, not to perform an unrequested rewrite.

(For a critical-app fix, this verbal go-ahead covers the *plan*; the careful flow's preview in step 5 is where the user approves the actual change before it goes live.)

## 5. Fix what you can: quick live fix, then defer the hardening

If the issue is **not fixable from here** (per B), do not fake a fix: explain what it needs -- a change in mngr, which lands as its own PR there and reaches this workspace when the template moves its pin, or a new version of the desktop app -- and go report it (step 6).

If it **is fixable from here**, unblock the user fast, then harden in the background. *How* you apply the fix depends on the creation:

- **A critical app** (the shell `system/apps/system_interface` -- the workspace UI: the desktop with its windows, taskbar, and launcher -- the chat, the terminal, or any app whose `app.toml` says `critical = true`): **never edit it directly here.** Because your checkout is the one being served, a hand-edit-and-rebuild can take the user's entire UI down with no surface left to show an error. Route the fix through **`update-app`**, which reads the manifest and follows its careful flow: a preview lets the user approve the change, and the go-live pre-flights on a throwaway port and auto-rolls-back on failure -- the only safe go-live for these apps. Since `/assist` shares the work dir and can spawn the worker, you drive that flow yourself.
- **A skill, or an app whose code is broken:** make the quick fix live so the user is unblocked now, then, once they confirm it works, defer the hardening (tests, review gates, isolated verification) to the **`update-creation`** skill rather than treating your inline edit as the finished article. Its worker hardens your fix without diagnosing the fault again. Use **`update-app`** instead if the fix is to add, remove, or reconfigure a service rather than repair its code.
- **User-written code:** make the fix live and verify it actually resolves the problem (run it -- don't assume). This is the user's own code, so there is no lifecycle skill to defer to; just tell them what you changed.

Whatever the path, verify that the symptom you reproduced in step 1 is actually gone before you call it fixed, and tell the user plainly what changed.

## 6. Report built-in issues to imbue

Report **any built-in-code issue** (per A) to imbue -- even if you already fixed it (the upstream copy still needs the fix). Do **not** report purely user-created issues; those are yours and the user's to handle.

Send it as `.agents/shared/references/report-built-in-issues.md` describes: exactly one report per pass, covering every built-in issue you found, which pops a pre-filled modal for the user to review and send.

## Summary of decisions

Always confirm the diagnosis and plan with the user (step 4) before applying any of these.

| Cause is...                                   | How to fix it                                                                 | Report to imbue? |
|-----------------------------------------------|-------------------------------------------------------------------------------|------------------|
| User-created code                             | Fix live, verify it works                                                     | No               |
| Template built-in: a critical app (the shell, the chat, the terminal) | Route through `update-app`'s careful flow (never edit the served tree directly) | Yes              |
| Template built-in: a skill or app             | Quick live fix, then defer hardening to `update-creation` (`update-app` for service config) | Yes |
| Other template built-in (scripts, etc.)       | Fix live, verify it works                                                     | Yes              |
| mngr (installed from the pinned commit)       | Cannot -- report it; a change there is its own PR in mngr                      | Yes              |
| Outer app (`apps/minds`, `mngr_forward`, `mngr_latchkey`) | Cannot -- needs a new app build                                    | Yes |
