---
name: fetch-process-show
description: "Fetch data from somewhere (an external service, an API, a third-party source, uploaded data), process it, and show it to the user -- the \"go get all this stuff, do something to it, and put it in front of me\" task. Use when the ask is to retrieve real data or process real data the user uploaded, transform/summarize/classify it, and surface the result. Comes before build-app even when the ask names the surface rather than the data (\"build me a dashboard over this dump\")."
metadata:
  author: imbue
---

# Fetch, process, and show data

The ask is "go get this data, do something to it, and show me." The goal is a
real result in front of the user *fast*, and the expensive work in the
background: the user sees a first version built on the real data, and while
they look at it a worker starts turning the fetch into a tested, reusable
pipeline.

**The fetched sample is the single source of truth.** `sample.json` seeds the
first surface and defines the shape the pipeline must reproduce, and every
surface renders it until the pipeline's output replaces it. Nothing downstream
may invent a second, different way of producing the data.

## Contents

- Conventions
- Clarify and scope
- Validate auth/latchkey first
- After the first fetch
- A result with no web view
- Start the pipeline worker
- Deliver surfaces -- one at a time, all from the single source of truth
- Re-fetch while crystallize is running

## Conventions

Pick a short kebab-case slug `$SLUG` for the task (e.g. `fetch-emails`,
`email-slack-connections`). It is used for:

- Runtime path: `data/.tasks/fetch-process-show/$SLUG/`
- Sample data path: `data/.tasks/fetch-process-show/$SLUG/sample.json`
- Slug passed to `crystallize-creation` (reused as its `$NAME`)

## Clarify and scope

Before you start your first progress step, read
`.agents/shared/references/stopping-for-the-user.md`: it names the only
reasons to stop before the user has seen a result, and how and when to state
the defaults you chose in their place. There is no plan to approve. Do a small
research pass, with these data specifics:

When the data comes from a service datalib supports (Slack, Linear, email,
GitHub, Notion, chat history and more), first decide with the `datalib`
skill's "When datalib fits" whether to fetch it through datalib's local copy
instead of the service's API: a copy that is kept current, searched or shown
in a page usually belongs there. Its sources sign in through the same
connections, so the auth check below still comes first.

For external services, load the `connect-external-service` skill first (it routes
you to the user's connected accounts, a new connection, an MCP server, a key on
a secret card, or the browser, and documents the permission requests and
credential handling you need before running any
`latchkey` command), then run:

```bash
latchkey services list
latchkey services info <svc>   # REQUIRED for each obviously-involved service
```

`list` only names the services latchkey knows; `info` shows a service's actual
credential state and whether you'll need to trigger an auth flow next.

For a service latchkey does not cover, the skill's routing table names the next
row to try; 1-2 web/docs searches are enough to tell which is workable. Stop as
soon as you know a workable way in.

Say how you will reach the data in your one line of assumptions ("I'll read
these from your Gmail; you'll get a card to approve"). The card, the sign-in or
the key is the stop, not a description of it. For `latchkey auth set`, give the
exact command for the user to run.

## Validate auth/latchkey first

The risky dependency for data work is **the data source's auth**.

**If latchkey is involved in any component of the task, authenticate and test it
first -- before anything else.** Even if the latchkey-backed piece is a small
part of a larger pipeline, get it working end-to-end (auth flow completed, a real
API call succeeds) before building anything else. Latchkey auth is the single most
common source of late-stage failure in this flow; failing fast avoids wasted work
on downstream components you'd have to discard if auth turns out unavailable. For
multi-service asks, validate each uncontrolled dependency independently, then the
combined operation.

- Latchkey setup is part of the normal flow, NOT a failure. Follow the
  `connect-external-service` skill for auth/permission handling.
- A failure is when setup itself fails, or post-setup calls don't work. On
  failure, surface a specific cause AND propose 1-2 concrete alternatives before
  asking the user to choose.

Keep validation code simple -- inline bash, `uv run --no-sync python -c`, or short scripts
under `data/.tasks/fetch-process-show/$SLUG/` if substantive.

## After the first fetch

Fetch a small real slice and process it. Keep it throwaway: no production
scripts, services, tests or commits yet, and doing the processing by hand, in
context, is fine as long as the *output* is real. Save it to
`data/.tasks/fetch-process-show/$SLUG/sample.json`, with each record's **raw
payload and a source reference** beside the processed fields: the first
surface renders this file, and per the preserve-and-surface principle it
must be able to show the raw record and link to its source.

What the sample, and so the first surface, must show:

- **Demonstrate, don't assert.** Every claim about how the data will be
  processed is visible in it. If you say "newsletters become article lists,"
  it *shows* an extracted article list.
- **Cover every shape, not the first N.** It exercises every distinct data
  shape the task involves: the kinds the user named ("newsletters, action
  items, GitHub, events" are four processing paths) and structural edge cases
  (an empty variant, a malformed or plain-text-only record, single-item and
  multi-item). The most recent N records silently omit whatever did not
  happen to appear recently. **A path not shown is a path not verified.**
- **Missing shape: flag it.** A shape the task implies with no real instance
  available is not skipped: show what your processing would produce for a
  made-up one, say it is made up, and invite a real example.

Then, for a result with a web view, go on by what you doubt about the data:

- **No specific doubt.** Hand `sample.json` to `build-app`, whose sketch
  renders it, and start the pipeline worker (below) once that sketch is on
  the user's screen. Do not paste a sample into the chat, and do not ask the
  user to confirm the data first.
- **A doubt about the content** (which records belong, how they are
  categorized) while the shape is right. The same, and give `build-app` the
  one question to ask beside the sketch. If the user accepts the sketch
  without answering, your default stands.
- **A doubt about the fundamental shape** (you may be fetching the wrong kind
  of thing). Stop before any sketch: one question in the user's terms when
  the doubt fits in a sentence, a short inline sample with that question when
  they have to see records to judge.

A doubt is something you can name. Not being certain is not one.

### Cost gate for metered batch steps

When the real processing method is a *metered* automated call (an LLM completion,
a paid API) -- as opposed to you doing it in-context -- follow
`references/cost-gate.md` before scaling it, here or later in a surface: measure
cost and runtime on the small sample, report an extrapolation to the full set,
and scale only after a thumbs-up.

## A result with no web view

A digest, a summary or a list delivered in chat is its own first result.
Deliver it, in the channel the user asked for (a brief natural-language
summary by default; a table or structured prose when clearer), with the
assumptions that shaped it. Do not show a sample and wait for it to be
confirmed first: feedback on the result changes the result, and you deliver
it again with the change visibly applied.

Process a sample ahead of the full set only when the full set is a spend or a
long metered run (the cost gate above).

No pipeline worker starts from here. When the result is something the user
will want again, `crystallize-creation` offers to make it reusable, and its
worker starts on their yes.

## Start the pipeline worker

The thorough pass (real tests, review gates, polish) runs in the background,
never in this chat, as a **`crystallize-creation` worker** (the crystallize
operation, creation = a script-centric **skill**).

**Start it once the first sketch is on the user's screen and you have told
the user about it, before you end that turn**, so they are reading and
looking at the sketch while the launch runs, which takes minutes. Words
written after the launch reach them only when it is over. So write the
message that presents the sketch, with everything `build-app` step 4 puts in
it, as the last thing in the progress step that showed it; close that
progress step, launch in one of its own, and end the turn with one line. Hold
the worker back only while you can name a doubt about the data's shape, and
start it once that is settled. When the user has ruled a sketch out, there is
nothing to show them first: start the worker as soon as the real slice is
fetched and processed, before you build the app, and say what it is for where
you tell them you are building.

Say what the worker is for in one line of that message, in the terms of the
ask ("While you look at this, I'm setting up the part that pulls the live
stories"). It is how the thing they asked for becomes real, never a feature
of its own: in your message and in any progress title, no "refresh",
"pipeline" or "background process", and nothing the user did not ask for.

1. **Kick off `crystallize-creation`** with `type=skill` and
   `source_artifacts_dir: data/.tasks/fetch-process-show/$SLUG/` in the task
   frontmatter, reusing `$SLUG` as its `$NAME`.
2. **Launch the lead-proxy poll** (through `system/scripts/workspace_bare_scripts/run_in_background.py --waiter`)
   for worker reports, per `crystallize-creation` Step 5 /
   `.agents/shared/references/lead-proxy.md`, *before* you end the turn.
   Without it the worker's outline is never answered and its pipeline never
   applied. When the pipeline has a metered step, read
   `references/cost-gate.md` before you answer the outline.

While the worker runs:

- **A reaction that changes what is fetched or how it is processed** goes to
  the worker as a correction ("Re-fetch while crystallize is running"). Once
  the pipeline is merged and its worker gone, it is an `update-creation` pass.
- **A redirect of the basic idea** ends the pass: destroy the worker with its
  work (`create_worker.py destroy --name crystallize-$SLUG --delete-branches
  --discard-unmerged`), close its ticket, and put back anything of it you
  merged (`git revert -m 1 <merge commit>` for each merge of its branch,
  newest first). Its armed poll then ends with no report, which is not a
  failure to act on.
- **A result that arrives while the first sketch is still waiting** is
  applied like any other.

Lead-proxy ownership of the worker continues until it reports a terminal
status.

## Deliver surfaces -- one at a time, all from the single source of truth

**Single source of truth.** Every surface renders `sample.json`, and once it
lands, the crystallized pipeline's output -- never a parallel
re-implementation (heuristics, regex, a stub classifier). When the pipeline is
ready, point the surface at its output. Crystallization is when the worker may
improve the output schema, so diff the new output against the sample; if the
shape changed, adapt the surface, and the line you tell the user when the pass
is live says what is different and offers to put it back.

**Surface the raw data and its source from the first version.** Per the
preserve-and-surface principle, the first surface -- not just the
crystallized one -- includes a clean, unprompted affordance to view each record's
raw payload (rendered in its native format -- "view raw email" shows the rendered
email, not HTML source) and jump to its source (e.g. "open in Gmail").
**If the surface is a web view, use the `build-app` skill**: hand it
`sample.json` so its sketch renders real data, with the one question when you
have a content doubt. It covers the same raw-data requirement, including
rendering untrusted HTML safely. A surface rendering the sample is still a
sketch, however real its routes are: `build-app` takes the sketch down when
the real build starts and shows the app again only when it reads the
pipeline's output (its steps 5 and 6).

Additional surfaces (scheduling, persistence, history, live integration) each get
their *own* delivery and feedback gate -- even when the user's original prompt
enumerated several. An approval of one is not blanket approval for the rest.
Build one, ship it, ask "want me to add scheduling next, or stop here?", wait,
then build the next.

## Re-fetch while crystallize is running

If the user asks to re-fetch while the in-flight crystallize is still running,
just run the manual flow again -- the two are not in conflict.

If the re-fetch reveals something the worker would actually need (wrong endpoint,
missing auth scope, the user changed their mind about which fields matter), send a
short note to the worker:

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py reply \
    --task-file data/.tasks/harden/crystallize-$SLUG/task.md \
    -m "<short note about what changed>"
```

This keeps the crystallized skill up-to-date with the user's requirements. When
the worker's outline or its finished pipeline reaches you, check that it
incorporated the newer requirements.
