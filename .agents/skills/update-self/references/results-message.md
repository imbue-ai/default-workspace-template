# Composing the user-facing messages

These rules govern every user-facing message an update pass produces: the
results message after the apply, the decision message a Step 4 hold ends on,
a `stuck` result, and the note each paused chat gets when it resumes.
Whenever the update cannot simply proceed, the message names the blocker in
plain terms and **proposes a way forward, or invites the user to resolve it
with you** -- it never dead-ends. What varies is how much mechanism to keep:
the results message drops technical detail the user cannot act on; a `stuck`
message deliberately preserves it, verbatim, in a marked block, so it
survives being pasted into a bug report.

## Contents

- The results message
- What the pass did on the user's behalf
- The resume note
- Language rules
- The `stuck` message
- The decision message

## The results message

The `done` report is the lead's raw material -- a technical digest of
changelog sections, conflicts and resolutions, change classes, impact
analysis and validation. **Do not forward it verbatim.** It stays under
`data/.tasks/update-self/reports/` (offer to show it), and the results message
is composed from it, delivered *after* the apply. It is the one thing the user
reads about the whole pass: what changed, every decision made on their behalf,
any caveats, and the standing offer to roll back anything they don't like.

Write it for a non-technical reader skimming top to bottom, in this order:

1. **Verdict headline** (one line): "your workspace is updated", "updated, with
   one thing to know", or -- after a rollback -- "the update hit a problem, so
   I undid it; everything is safe".
2. **What's new** -- always first after the headline, and *detailed*: carry
   the worker's digest in prose a lay reader parses (what each change does,
   not file names), release by release. When the worker reports a `note`,
   pass it on as written. Some readers want the specifics; the rest
   skim it.
3. **Conflicts** -- "none", or what needed reconciling. When the worker kept
   local code over the release's version, do not present that as settled: say
   what was kept, what the release's version would have changed, and offer
   the alternative in the same breath ("I kept your version; if you'd rather
   match the official release exactly there, I can do that instead").
4. **Your customizations** -- anything the report classed intact-but-changed:
   what moved or changed (before/after, with the worker's evidence when the
   surface supports it) and the offer to restore the old arrangement. A
   cannot-be-kept creation never reaches this message unresolved; it ended
   the pass at the Step 4 hold, with the decision message instead.
5. **Validation** -- did the suites pass; is any failure pre-existing or
   unrelated. When the worker's rule ran none of them (the update touched
   nothing of theirs), say that the release arrived exactly as it was shipped
   and tested -- never that checks ran and passed.
6. **Your chats** -- only when the worker's Step 4d verdict was `needed`,
   `restart-agents` names any chat, teardown restarts this chat, or the
   report's **Agent restarts** names a change that reaches only newly created
   chats. Say which chats and background agents were restarted to pick up the
   new version (if any), that their conversations carry over, and, when
   teardown restarts it, that this chat restarts itself right after this
   message. A chat the pass paused
   and brought back after the update landed started on the new version; it
   belongs under the next item, not here. Name each one that was busy and
   left running, say it is still on the previous version, and ask whether to
   interrupt and restart it now; name any restart that failed the same way.
   Beside them, name each chat `restart-agents` lists under `not_updated`: it
   was restarted and works as before, but could not be brought fully up to
   date, and the next update tries again. A
   change that reaches only newly created chats, whatever the verdict, is one
   line with the offer of a fresh chat.
7. **What I did to make room** -- only if any: every action the pass took on
   the user's behalf under its licence, each with its undo still on offer
   (below).
8. **Caveats** -- only if any: rebuild-only items the running workspace still
   lacks until a recreate (never one the report marks covered live: a
   recreate would land in the same state), incomplete provisioning, a
   missing backup, unfinished work from an earlier update attempt that Step 3b
   set aside, a deviation the worker disclosed that could not be closed.
9. **Pre-existing issues** -- only if any, and only after verifying
   attribution (the worker guide's Step 4a): whether each lives in **built-in** code
   (present at the target ref -> report upstream) or the **user's own** code.
   Never call built-in code "workspace-added".
10. **The offer** -- see the language rules.

When the report marks a surface's merge work nontrivial (the shell, a user
app), name that surface, say what was reconciled, and attach the
rollback offer to exactly that piece: the live workspace is the review surface,
since the unattended pass stands up no previews.

## What the pass did on the user's behalf

The licence (`freeing-memory-for-an-update.md`, "The licence") lets the pass
act without asking; the results message is where the user learns of every
such action, and how to undo it.
List each, in plain terms:

- **Each chat and background agent it paused** (the lines `run-status
  stop-chats` printed): that it was paused for the update and has carried on,
  and for a background agent, that its chat was told to pick it back up. One
  that was idle when paused to make room stays stopped (`run-status
  resume-chats` printed `Left <name> stopped` for it): say so. Name any that
  could not be started again. For either, say that sending it a message brings
  it back. One it printed `Left <name> as it is` for was started again since
  and is running. The main chat's line says it was interrupted instead: say its
  work was stopped for the update and it was told what changed.
- **Each background command that was stopped** with a paused chat: that it was
  interrupted and its chat was told to run it again.
- **Each cache, old worktree, or snapshot it pruned**, with what it held: a
  cache refills on its own the next time it is needed; a worktree or snapshot
  is gone, so say what was in it.
- **The work-in-progress commit**: that unfinished work from other chats was
  saved as it stood, so nothing was lost, and that you can split it up or put
  it back uncommitted if they prefer.
- **The machine's software it had updated** (the line Step 3a's
  `update-machine` printed, when it says the machine updated): that the
  workspace's machine was updated to that version first, because the release
  needs it, and that requests to connected services paused for a few seconds
  while it restarted. There is no undo to offer: a machine does not go back
  to an older version.
- **The browser or an app it stopped**: name each one, say it was stopped to
  make room for the update, and that an app is running again or that a browser
  kept its tabs and starts the next time they open it. One whose window they
  had open is worth saying plainly: the window stayed where it was and the page
  works again. If something could not be started again, say which, and that
  opening it starts it.

## The resume note

`run-status resume-chats` sends each chat the pass paused one note
(`python/update_self_skill/update_resume_note.py` composes it), so you never write it by hand.
One that was idle when paused for memory, chat or background agent, is left stopped and
gets no note, nor is it named in its lead chat's note.
The chat shows the user only its summary line, as a notice labelled "Workspace
updated" (or "Workspace update not applied" when the update did not land),
saying the chat was paused for the update and is carrying on. The rest is for
the chat's agent: the version that landed, that files may have changed so it
should re-read before it continues, the commit that saved any uncommitted work,
the background commands of its that were stopped, and the background agents of
its that were started again and need a message to carry on.

## Language rules

The vocabulary for everything the user reads is
`data/.tasks/update-self/skill-at-target/.agents/shared/references/user-facing-language.md`.

Include only what the user is likely to care about or have an opinion on. A
deferred item with no consequence they can see (a pending-recreate item whose
difference they would not notice) is one line at most, or nothing; a change to
something they built, or a decision they might have made differently, always
makes the cut.

Detail in the informational sections (2-5); plain language at the decision
points -- the headline, the question about chats still on the previous version
(6), any caveat that needs the user's action, and the closing offer. Those
carry no jargon: never "merge", "land" or "fast-forward" there. Frame the
close around *what changed in their workspace and how to undo it*: "Your
workspace is updated -- if anything looks or behaves differently than you'd
like, tell me and I can put it back."

Drop dependency and lockfile mechanics unless the user must act. Never print a
command *you* will run; describe it ("I'll refresh it automatically if it comes
up"). Show a literal command only when the user must run it themselves.

## The `stuck` message

Nothing is merged or applied. Read
`data/.tasks/update-self/skill-at-target/.agents/shared/references/lead-proxy/worker-failure.md`
and surface the failure as it says; if the user then overrides it,
`resuming-after-stuck.md` resumes the pass. This is the one message where
detail is preserved, because it gets pasted into bug reports.

Two parts: a plain-language lead for the user (what happened, what it means --
"I couldn't complete this update cleanly; your workspace is untouched and
nothing was applied" -- and a next step or an offer to work through it
together), then a clearly-marked technical block for whoever they escalate to:
the target ref, the step or phase that failed, the specific file or component,
the actual error text or log excerpt verbatim, and a pointer to the full
report and logs under `data/.tasks/update-self/reports/`. Never leave the user
at a dead end, and never hand them a failure too vague to be useful in a bug
report.

## The decision message

What a Step 4 hold ends on. From the user's point of view: what they built,
what the update does to it, the worker's before/after evidence, and the
concrete choices -- apply the update and lose it, skip the update, or the
worker's best adaptation -- with a recommendation. Reassure that nothing has
been applied and the workspace is untouched, and that nothing is waiting on
them: the workspace runs as usual, and whenever they answer here, the update
picks up from where it stopped (`resuming-after-a-decision.md`). Name
anything the pass did on their behalf before it stopped, as the results
message would.
