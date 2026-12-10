# Streamline the build flows

The flows an agent follows to make something new (`do-something-new`,
`fetch-process-show`, `build-app`), to change an existing app (`update-app`),
and to finish a background pass (`crystallize-creation`, `update-creation`,
`heal-creation`) stop and wait for the user more often than the user needs.
This plan removes the stops that do not earn their keep and keeps the ones
that do. The evidence is in `findings.md` beside this file.

## Refined prompt

let's spec out the improved flow, i think. assuming there are open questions here.

* Before the first thing the user sees, the agent stops only for: access only the user can grant, which account or source when several are plausible, spend or a long metered run, anything outward-facing or destructive on real accounts, and an ask whose core is ambiguous. Everything else is a stated assumption and the agent keeps going.
* That list of allowed stops lives once, in a shared reference the flow skills link; it is not made a workspace-wide rule.
* The agent states its assumptions twice: one line before it starts working, so a correction can land during the build, and the ones that shaped the sketch again (three at most) in the message that presents it.
* When the agent doubts the content of fetched data (categorization, filtering) but the shape is right, it goes straight to the sketch on real data and asks one targeted question alongside it.
* When the agent doubts the fundamental shape of the data, it stops before any sketch: one question in the user's terms when the doubt fits in a sentence, a short inline sample with that question when the user has to see records to judge.
* A data ask with no web view (a digest, a list in chat) is delivered as its result, with no sample to confirm first. A sample comes first only when the full set is a spend or a long metered run. No pipeline worker starts for it; if the user will want it again, the offer to make it reusable is `crystallize-creation`'s.
* The pipeline worker starts once the first sketch is on the user's screen and the message about it is written, before that turn ends, so the user is looking at the sketch while the launch runs. It is held back only while the agent can name a specific doubt about the data's shape; the bar is a concrete doubt, not the absence of certainty. The agent says what the worker is for in one line, in the terms of the ask, and never as a feature of its own. The spend on asks that go nowhere is accepted, and later corrections reach the running worker.
* A pipeline worker that finishes while the first sketch is still waiting has its result applied; it is discarded only if the user redirects the basic idea.
* When a background pass finishes, the final approval goes away for update, heal, and every crystallized skill, including one from a finished turn, whose up-front yes before launch stays and covers it. The outline still goes to the lead, which answers it quietly from what it knows; it reaches the user only where it carries a spend estimate. The emergent-update design approval reaches the user only when the change has a user-facing effect.
* A finished pass is applied without being held, including behaviour or storage changes that go beyond what the user asked for; each such extra is named in the one line. The one held case is a pass that would remove records the user already has, through a new retention limit or any other way.
* A worker's open decisions no longer wait for an approval: it picks what it would recommend, the pass is applied, and the note names the choice with the alternative on offer. A decision blocks only when choosing wrong cannot be put back later (data lost, something sent, money spent) or the worker cannot name an option it would recommend.
* The one-line note offers to put things back only when the pass changed something the user can see or use differently.
* When the original ask named several pieces, the agent still asks before building each further piece.
* The New Tab "Build a new app" starter prompt becomes "I want to build a new app. Help me work out what it should do and then build it for me".
* The build-app sketch gate is loosened in this work.
* Showing a sketch always ends the turn; the agent never shows a sketch and keeps building. The first sketch always waits for the user's reaction or the sketch's "Looks good, build it" button.
* After the user's first reaction, the agent builds for real with their changes in it, saying the core seems solid so it is building things out instead of sketching further, unless the reaction (1) redirects the basic idea, (2) changes something costly to rebuild if wrong that the agent cannot pin down from what they said, or (3) adds an interaction whose own look and behaviour are in question (a multi-step flow, a drag, a compose-and-review screen) and worth trying before it is built, all the more when trying the real one would touch a real service. Only those three get another sketch. A plain button with an obvious effect is not one of them, even when its effect lands on a real service.
* There is no limit on sketch rounds, but with each further round the agent recommends building the real thing more strongly; it never builds for real while the user keeps asking for fundamental changes.
* The app is either a sketch or real, never a mix: if any part needs another sketch round, the whole thing stays a sketch for that round.
* A reply to a sketch that neither approves nor asks for a change is answered, and the agent asks once more, in one line, whether to build it for real.
* A preview of a change to an existing ordinary app does not follow that rule. Each change the user asks for goes into the preview, and the real app changes only on their yes. The preview is already the change built, so another round costs no more than applying it, and the app it would replace is one the user relies on.
* A change to an existing app gets a preview first when it is a meaningful shift in look and feel, when it is costly to redo if wrong, or when it adds an interaction worth trying before it is built; a new capability on its own no longer means a preview.
* The careful flow for the workspace's own desktop and chat keeps its order: thorough background checks, then go-live. Applying look-only changes before the checks is a later follow-up.
* In the careful flow an explicit yes stays the bar for a preview, asked at most once per round, and a clear "it works" or "amazing" counts as that yes.
* Nothing in the careful flow's apply path or rollback banner changes in this work.
* The plan carries the handful of numbers each decision rests on in its Overview, and a short findings file beside it holds the per-gate tables and the caveats, with no user content.
* The follow-ups this surfaced are listed in the plan's Open questions and filed as Linear tickets when the PR goes up.
* The decisions stand as made, including starting the pipeline worker before anyone has reacted to the sketch and applying a finished pass's unrequested extras without holding them.
* Acceptance is: eval runs before and after on `time-to-mock` and `data-pipeline`; a live run of every flow in a dev workspace on Claude, plus one end-to-end pass on Codex as a smoke check; and your own hands-on pass.
* New eval tasks for the gaps are a suggested list in the spec and PR body, built later after discussion with Maciek and Nayana.
* The edits the existing eval tasks need are listed in the spec and PR body, not made in this work.
* "Two plausible accounts, one blocking question" gets no dedicated test.
* The plan file lives in the template at `docs/system/blueprint/<slug>/`, on its `gabriel/mind-760` branch.
* One PR for now, built on the MIND-828 sketch changes already under way and on MIND-695 as it appears; the spec does not dwell on that coordination.

i'm handling hardening not running separately. similarly, sketches being confusing is something i'm handling separately.

* Hardening that never starts is MIND-695 (the Caretaker runs it); clearer sketches with buttons to move on are MIND-828.

## Overview

- **The problem.** In 272 real chats that ran these flows, the agent stopped
  and waited 1,722 times. Most of those stops asked for something the agent
  could have defaulted, and several left the user with nothing usable.
- **Plan approval is mostly a formality.** Of 234 plan stops, 26% got a bare
  "go ahead", 44% got information the agent could have defaulted or taken
  later on a concrete result, and 9% got something it truly needed (almost
  always which account, folder or file). Chats with a stop before the first
  thing to look at took a median 10 minutes to get there; chats without took 6.
- **Questions with nothing to look at lose people.** 20% of question-only
  stops never got a reply, and half the answers were defaultable. So the
  inline data sample is not replaced by more questions: the agent goes to a
  sketch on the real data.
- **The data sample rarely catches wrong data.** Of 80 sample confirmations,
  about 3 corrected data that was actually wrong. The rest approved it, added
  a filter rule, or asked for a feature, all of which work as well on a sketch,
  or on a result delivered in chat.
- **The sketch gate strands people.** Of 126 chats that reached a sketch and
  were seen to their end, 67 got a working version and 41 ended with the
  sketch still waiting for an explicit "looks right". Only 7 of 409 sketch
  replies changed what the app stores, which is the rework the gate exists to
  prevent. So the first sketch still waits, and after that the default is to
  build for real.
- **Nobody rejects finished background work.** Of 71 final approvals, none
  was rejected in 51 replies, a quarter waited over 3 hours, and 6 were never
  answered, so that work was never applied. A pipeline pass reached its
  approval ask in a median 25 minutes and finished in a median 136. The
  approval goes away.
- **Starting the pipeline early removes a dead wait.** A sketch that is
  confirmed leaves the screen until the app reads its real data. A pipeline's
  first usable version took a median 16 minutes after launch, so the worker
  starts once the sketch is on screen, not after it is approved.
- **Changing an existing app is already mostly friction-free, and safe.** Of
  204 changes applied straight to a live app, one user wanted the old version
  back and three said it was the wrong direction; three of those four were
  look changes. So previews stay for a meaningful shift in look and feel and
  for anything costly to redo, and a new capability no longer needs one.
- **The workspace's own desktop and chat keep their careful flow.** Its long
  wait is after approval (median 59 minutes to go live), which is the checks
  running before the apply. That order stays. Only the approval wording
  changes.
- **Out of scope.** When the hardening pass starts for a working app
  (MIND-695), and how a sketch looks and is answered (MIND-828: the answer
  buttons, sketch-or-real with no half-real stage). This plan is written
  against the MIND-828 shape of `build-app`.
- **All of it is prose.** The gates live in skill and reference text; no
  script enforces a gate name. The one code change is the New Tab starter
  prompt.

## Expected behavior

### Before the first thing the user sees

- The agent stops and waits only for one of five reasons:
  - access only the user can grant (a permission card, a sign-in, a key, a
    file to upload);
  - which account or source, when several are plausible and a wrong guess
    wastes the fetch;
  - spend or a long metered run (the cost gate, whose estimate covers the
    use the user asked for, not a schedule or refresh rate nobody asked for);
  - anything outward-facing or destructive on the user's real accounts;
  - an ask whose core is ambiguous, where the agent cannot name a sensible
    default reading.
- Nothing else stops it. There is no "here is the plan, go ahead?".
- Before it starts working, the agent says its assumptions in one line
  ("Building this for just you, starting empty; say if that's wrong"). The
  user can correct it while it works.
- When it presents the sketch, it repeats the assumptions that shaped what is
  on screen, three at most.
- A blocking question is one question, in the user's terms.

### Fetching data for something with a web view

- The agent connects, fetches a real slice, and processes it, as today.
- With no specific doubt about the data, it goes straight to a sketch that
  renders the real slice. It does not paste a sample into the chat and does
  not ask the user to confirm the data first.
- With a doubt about the **content** (which records belong, how they are
  categorized), it still goes to the sketch, and asks one targeted question
  in the message that presents it. The user answers while looking at it. If
  they press "Looks good, build it" without answering, the agent's default
  stands.
- With a doubt about the **fundamental shape** (it may be fetching the wrong
  kind of thing), it stops before any sketch. It asks one question when the
  doubt fits in a sentence, and shows a short inline sample with that question
  when the user has to see records to judge.
- The sketch covers every kind of record the ask involves. A kind with no
  real example is shown with a made-up one and said to be made up.

### Fetching data with no web view

- A digest, a summary or a list delivered in chat is delivered as the
  result, with the assumptions that shaped it. There is no sample to confirm
  first: feedback changes the result.
- A sample comes first only when the full set is a spend or a long metered
  run, which is a reason to stop of its own.
- No pipeline worker starts for it. If the user will want the result again,
  `crystallize-creation` offers to make it reusable.
- The plan stop before it is gone, as everywhere else.

### The pipeline worker

- The worker that turns the fetch into a tested, reusable pipeline starts
  once the first sketch is on the user's screen and the agent's message about
  it is written, before that turn ends. The user is looking at the sketch
  while the launch runs.
- The message says what the worker is for in one line, in the terms of the
  ask ("While you look at this, I'm setting up the part that pulls the live
  stories"). It is never described as a feature of its own, and nothing the
  user did not ask for (a refresh, a schedule) is mentioned or priced.
- It is held back only while the agent has a specific, nameable doubt about
  the data's shape, and starts once that is settled. Absence of certainty is
  not a doubt.
- A reaction that changes what is fetched or how it is processed is sent to
  the running worker as a correction.
- A worker that finishes while the first sketch is still waiting has its
  result applied.
- If the user redirects the basic idea, the worker is stopped and its work
  discarded.
- A chat-only result starts no worker.

### The sketch (new app)

- Showing a sketch ends the turn. The agent never shows one and keeps
  building behind it.
- The first sketch waits for the user's reaction or the "Looks good, build
  it" button.
- After the first reaction the agent builds the real app, with the user's
  changes in it. It says so in a line: the core seems solid, so it is building
  things out instead of sketching further.
- Only three kinds of reaction get another sketch round:
  1. it redirects the basic idea (a different kind of app, a different main
     screen);
  2. it changes something costly to rebuild if wrong (what is stored, who
     shares it, a new source or integration) and the agent cannot pin the
     change down from what the user said;
  3. it adds an interaction whose own look and behaviour are in question (a
     multi-step flow, a drag, a compose-and-review screen), so the user can
     try how it works before it is built. This matters most when trying the
     real one would touch a real service.
- A plain control with an obvious effect is not the third kind, even when the
  effect lands on a real service. "Add a trash button that moves an email to
  the trash" is built for real.
- Colors, fonts, wording, layout, content fixes, and features that are only
  more screen never cause another round.
- There is no limit on rounds. With each further round the agent recommends
  building the real thing more strongly. It never builds for real while the
  user keeps asking for fundamental changes.
- The app is a sketch or it is real. If one part needs another round, the
  whole thing stays a sketch for that round.
- A reply that neither approves nor asks for a change (a side question, an
  unrelated request) is answered, and the agent asks once, in one line,
  whether to build it for real.
- The same rule governs the throwaway version in `do-something-new`'s
  "neither flow fits" loop.

### Changing an existing ordinary app

- A change gets a preview first only when it is a meaningful shift in look
  and feel, costly to redo if wrong, or adds an interaction worth trying
  before it is built (the third kind above).
- A new capability on its own goes live and is iterated on, like any
  contained change.
- When there is a preview, the first one waits, and each change the user
  asks for goes into the preview. The real app changes only on their yes
  ("go ahead", "looks good", "that works"); a yes that comes with a change
  applies the preview with that change in it. The agent does not press for
  the yes.
- A change to the shape of stored data still keeps the old data, as today.
- A new page or capability the user did not ask for in this request is still
  offered and waited on before it is built.

### The workspace's own desktop and chat

- The careful flow is unchanged in order: edit a copy, preview, approval,
  background checks, health-checked apply, rollback banner.
- An explicit yes is still required before the checks start.
- The agent asks for that yes at most once per round. A clear "it works" or
  "amazing" counts as yes.

### When a background pass finishes

- The worker no longer stops to ask "approve and save?". It commits and
  reports that it is done.
- The lead applies the result and tells the user in one line what they can
  now do, in their terms.
- If the pass changed something the user can see or use differently, the
  line says what is different and offers to put it back.
- If the pass made a behaviour or storage change the user did not ask for,
  the line names it.
- If the worker made a choice on the user's behalf, the line names the
  choice and the alternative.
- A pass that changed nothing the user would notice says only that the thing
  is now tested and sturdier, with no undo offer.
- One case is held: applying the pass would remove records the user already
  has, through a new retention limit or any other way (a cleanup, a dedup, a
  migration that drops a field). The agent asks before applying.
- The outline a worker writes before building still goes to the lead, and
  the worker still waits for the answer. The lead answers it without
  involving the user: it corrects the outline from what it knows (the user's
  standing rules, how the app will read the output, changes made since the
  worker started) and answers the worker's questions from the chat.
- The outline reaches the user in two cases only: it carries a spend or
  long-run estimate the user will incur, or it is an update whose design
  nobody discussed and which changes what the user sees or what the thing
  does. A question in the outline that only the user can answer is asked on
  its own, in one line, not by forwarding the outline.
- A worker with an open decision picks the option it would recommend and
  carries on. It stops with a question only when a wrong choice cannot be put
  back (data lost, something sent, money spent) or it cannot name an option it
  would recommend.
- A skill made from a finished turn is still never started without the user's
  yes. That yes covers the finished result.
- An app's pass already had no approval; it gains the same one-line note.

### Unchanged on purpose

- The agent asks before building each further piece, even when the original
  ask named several.
- The agent asks whether the working app is right before any hardening pass
  starts.
- The cost gate for metered steps, apart from what its estimate covers.
- Auth is validated before anything else, and a permission card is a normal
  part of the flow.

### The New Tab starter

- The "Build a new app" tile seeds: "I want to build a new app. Help me work
  out what it should do and then build it for me".
- The tile's description drops "one stage at a time".

## Implementation plan

Paths are in this repository. Every edited skill must pass
`validate_skill.py --edited`.

### New shared references

- **`.agents/shared/references/stopping-for-the-user.md`** (new)
  - The five allowed stops, each with one example in the user's terms.
  - "Everything else is a stated assumption": the one-line statement before
    work starts, and the repeat (three at most) with the first result.
  - How to word a blocking question: one question, the consequence in the
    user's terms, the default the agent would take.
  - What is not a reason to stop: persistence, refresh behaviour, single or
    several users, naming, look.
  - Written for any flow that makes or changes something; names no skill.
- **`.agents/shared/references/after-a-sketch.md`** (new)
  - The first sketch or preview waits.
  - For something new, the rule for the first reaction, opened as an
    instruction: stop changing the sketch and build for real unless it is one
    of the three exceptions, with a short test for each and two examples.
  - For a preview of a change to something the user already has: changes go
    into the preview, and only a yes applies it.
  - The line to say when moving on to the real build.
  - Recommending the real build more strongly with each further round, and
    never building for real against repeated fundamental changes.
  - Sketch or real, never a mix.
  - The reply that is neither approval nor a change: answer, ask once.
  - Linked from `build-app`, `update-app` and `do-something-new`.

### `do-something-new`

- **`.agents/skills/do-something-new/SKILL.md`**
  - Route for the hybrid: `fetch-process-show` fetches the data and hands
    `build-app` the real slice for its sketch. Drop "to confirm the data
    sample".
  - "Neither cleanly applies" loop:
    - step 1 links `stopping-for-the-user.md` and drops its own wording;
    - step 3 ("propose a small plan and wait for a go-ahead") becomes: say
      the approach and the assumptions in a line and carry on;
    - step 5 ("loop until they explicitly confirm") links
      `after-a-sketch.md`;
    - step 7 (ask before each further capability) is unchanged.

### `fetch-process-show`

- **`.agents/skills/fetch-process-show/SKILL.md`**
  - Opening: the goal is a real result fast and the expensive work in the
    background; remove "never build, test or automate a process the user has
    not confirmed".
  - "The confirmed sample is the single source of truth" becomes "the fetched
    sample": `sample.json` is still the one source every surface renders
    until the pipeline's output replaces it. It still carries each record's
    raw payload and source reference.
  - "Clarify and scope": link `stopping-for-the-user.md`. Remove the
    two-section plan and "Wait for approval before any further work". Keep
    the `datalib` decision, the `connect-external-service` routing and the
    `latchkey services info` requirement. The auth need is said in the
    one-line statement; the permission card is the stop.
  - "Validate auth/latchkey first": unchanged.
  - Replace "The sample loop" with "After the first fetch", three branches:
    - a web view and no specific doubt: hand `sample.json` to `build-app`;
    - a content doubt: the same, with the one question to put beside the
      sketch;
    - a shape doubt: stop, with one question or a short inline sample plus
      that question.
  - Keep "demonstrate, don't assert", "cover every shape" and "missing shape:
    flag" as rules for what the sample, and so the sketch, must show.
  - New section "A result with no web view": the result is delivered with
    its assumptions and no sample confirmation; a sample first only for a
    spend or a long run; no pipeline worker.
  - Cost gate: unchanged.
  - Replace "After confirmation" with "Start the pipeline worker":
    - when it starts (the first sketch on screen and its message written, no
      nameable shape doubt), and the one line that says what it is for;
    - the `crystallize-creation` hand-off (`type=skill`,
      `source_artifacts_dir`) and the poll, as today;
    - corrections go to it with `create_worker.py reply`;
    - a redirect of the basic idea stops it and discards its branch;
    - a result that arrives before the sketch is answered is applied.
  - "Deliver surfaces": when the pipeline's output shape differs from the
    sample, the agent adapts the surface. "Re-confirm with the user" becomes
    the finished-pass note (say what is different, offer to put it back).
  - "Additional surfaces each get their own delivery and feedback gate":
    unchanged.
  - "Re-fetch while crystallize is running": unchanged.
- **`.agents/skills/fetch-process-show/references/cost-gate.md`**
  - Reword "Gate 1" to "the worker's outline"; the rule (a spend estimate goes
    to the user) is unchanged.
  - The estimate covers the use the user asked for, not a schedule or refresh
    rate nobody asked for, and is raised once there is a measured number.

### `build-app`

- **`.agents/skills/build-app/SKILL.md`**
  - Standing instructions:
    - "Build nothing real before the user confirms the mock" becomes "before
      the user has reacted to the first sketch";
    - "Data from outside goes through `fetch-process-show` first": it hands
      over the fetched `sample.json`, not a confirmed one.
  - Steps list: step 1 is "Decide what blocks"; step 4 is "Show a sketch.
    *The first one waits; each further round ends the turn.*"
  - Step 1: link `stopping-for-the-user.md`; keep "record the defaults you
    chose"; add the one-line statement of assumptions before scaffolding.
  - Step 4:
    - the message that presents the sketch carries the assumptions that
      shaped it (three at most) and, for a content doubt handed over by
      `fetch-process-show`, the one question;
    - replace "Hard gate. Loop until the user explicitly confirms" with a
      link to `after-a-sketch.md`, read before acting on any reaction, and
      the two outcomes (another round, or step 5);
    - when `fetch-process-show` sent the agent here, the message that
      presents the sketch is not the turn's last: the pipeline worker starts
      after it;
    - keep closing the sketch window before changing it and pointing at the
      banner's buttons.
  - Step 5: entered on the button, an explicit yes, or a first reaction that
    is not one of the three exceptions. In the last case the reaction's
    changes are built into the real app and the agent says the line from
    `after-a-sketch.md`.
  - Steps 6 and 7: unchanged.
- **`.agents/skills/build-app/references/sketch-content.md`**
  - The sketch's note says when a kind of record is made up, and carries the
    content doubt in plain words.

### `update-app`

- **`.agents/skills/update-app/SKILL.md`**
  - Step 1 "Size the change":
    - larger scope is a meaningful shift in look and feel, a change costly to
      redo if its shape is wrong (a redesign, a new page, a change that
      touches the user's data), or an interaction whose look and behaviour are
      worth trying before it is built;
    - remove "a new user-facing capability" from the list;
    - replace "when in doubt, a change that alters what the user sees is
      larger scope" with "when in doubt, ask whether the user objecting would
      throw away a lot of work";
    - "loop until they explicitly confirm the shape" becomes a link to
      `after-a-sketch.md`'s rule for a change to something the user already
      has.
  - Link `stopping-for-the-user.md` where the skill asks before acting.
  - Step 6 names the passes it hands to; drop "proxies the gates".
- **`.agents/skills/update-app/references/critical-app.md`**
  - Step 2: keep "loop until they explicitly confirm the shape". Add: ask for
    the confirmation at most once per round, and treat a clear statement that
    the preview works or is liked as the confirmation.
  - Nothing else in the file changes.

### The worker's guides

- **`.agents/skills/harden-worker/references/op-crystallize.md`**
  - The shapes table and "Valid report `name:` values": a skill has an
    outline gate and no final gate.
  - Stage 2: unchanged in mechanics (deliver `outline-approval` and stop).
    The outline is written for the lead, says plainly when it carries a spend
    or long-run estimate, and lists the worker's questions with the answer it
    would pick for each.
  - Stage 6: no gate. Commit and emit `done`. Its body is the lines that were
    the final gate's own, then the closing lines `harden-creation.md` defines.
- **`.agents/skills/harden-worker/references/op-update.md`**
  - Committed path: a divergence between the change and its rationale is
    decided and named, or raised as a `question` by the new rule. Remove "for
    the user to adjudicate" at the final gate.
  - Emergent path: the design gate still goes to the lead. The outline says
    whether the design changes what the user sees or what the creation does,
    which is what decides whether the lead takes it to the user.
  - "Final gate, then hand off" becomes the `done` body.
  - Critical-app handoff: unchanged.
- **`.agents/skills/harden-worker/references/op-heal.md`**
  - Stage 6 becomes the `done` body. The critical-app exception is unchanged.
- **`.agents/skills/harden-worker/references/skill-outline-fields.md`** and
  **`.agents/skills/harden-worker/SKILL.md`**
  - Reword the gate sequence (an outline gate, then `done`), and say the
    outline's reader is the lead.
- **`.agents/skills/harden-worker/references/harden-creation.md`**
  - New section "The `done` report": the closing lines every pass's `done`
    ends with, defined once for all three operations. Four are new:
    - `User will notice:` nothing; or look and wording; or each behaviour or
      storage change, one line each, marked as asked for or not;
    - `Decisions made:` each choice made on the user's behalf, with the
      alternative;
    - `Retention:` each new limit on a store: which store, and the bound;
    - `Removes existing records:` anything else that takes away records the
      user already has once the pass is applied.

    A milestone whose commit carries such a limit or removal names it too.
  - The four lines every `done` already ended with (`References registered:`,
    `Outside footprint:`, `Undeclared couplings:`, `Flaky tests:`) move here
    from the operation guides, whose templates point at this section.
- **`.agents/shared/references/worker-reporting.md`**
  - "`name: question` is valid on every run": when to use it. Decide and
    report by default; stop only when a wrong choice cannot be put back or no
    option can be recommended. This holds for every worker, so the generic
    `done` body gains the `Decisions made:` line. The other three lines are a
    harden pass's alone.

### The lead's guides

- **`.agents/shared/references/lead-proxy.md`**
  - "Deciding: answer gate yourself vs. escalate":
    - remove the `final-creation` paragraph;
    - `outline-approval` is answered by the lead, always: correct what the
      worker could not know, answer its questions from the chat, approve the
      rest. It goes to the user only for a spend estimate or an undiscussed
      design with a user-facing effect. One question only the user can answer
      is asked on its own, not by forwarding the outline;
    - `question`: answer from context when possible, else ask the user.
  - "Terminal status" for `done`: a `Decisions made:` line is relayed to the
    user. The rest of what a finished harden pass needs is in `harden-lead.md`.
- **`.agents/shared/references/harden-lead.md`**
  - "Polling and proxying": reword the reason the poll must stay armed (a
    question or the finished result would otherwise never arrive).
  - New section "Before a merge: records the user already has": before any
    merge from the worker's branch, a milestone's included, if `Retention:`
    names a limit, check the live store; if applying would remove records
    that exist now, or `Removes existing records:` names anything, ask the
    user first.
  - New section "Telling the user what changed": the one-line note after the
    go-live, with the rules for what it names and when it offers to put
    things back.
  - New section "Putting an applied pass back": revert the merge, re-run the
    go-live for the creation's type, say that stored data is not restored,
    and say so if later work built on the pass and it cannot be put back
    cleanly.
- **`.agents/shared/references/harden-contention/takeover.md`**
  - The line that sends a `final-creation` gate to the user.
  - The last report is acted on after reading what the dispatching skill's
    poll step has its lead read.
  - The `done` step it resumes names the check for records the user already
    has, as `harden-lead.md` says, and ends with the one line to the user.
- **`.agents/skills/crystallize-creation/SKILL.md`**
  - Standing instructions and Step 5: the gates a skill pass emits.
  - Step 5's checks before a merge, a milestone's or the one on `done`, end
    with the check for records the user already has, as `harden-lead.md` says.
  - Step 3's task template: "Success criteria" says the lead approved the
    outline, and no longer mentions a final approval.
  - Step 6: the one-line note.
  - Step 1 (ask before crystallizing a finished turn): unchanged.
- **`.agents/skills/update-creation/SKILL.md`** and
  **`.agents/skills/heal-creation/SKILL.md`**
  - The gate lists, the task templates' success criteria, the check for
    records the user already has after the checks before the merge, and the
    go-live step's note.

### The New Tab starter

- **`system/apps/getting_started/frontend/src/views/startSomething.ts`**
  - The `build-app` option's `prompt` and `description`.
- **`system/apps/getting_started/frontend/src/views/startSomething.test.ts`**
  - Only if it pins the old text.

### Changelog

- `.agents/changelog/gabriel-mind-760.md` (skills and shared references).
- `system/apps/getting_started/changelog/gabriel-mind-760.md` (the starter).
- `system/changelog/gabriel-mind-760.md` (this plan and the findings).

### Not edited

- `docs/system/specs/do-something-new-skill/concise.md` and
  `docs/system/specs/worker-gates-via-main/concise.md` describe the earlier
  design and stay as written.
- The apply path, the rollback banner, `mock_frame.py`, and every script.

## Implementation phases

Each phase leaves every flow working. They land as one PR.

1. **Finished passes.** The worker's three operation guides,
   `worker-reporting.md`, `lead-proxy.md`, and the three lead skills. After
   this phase a pass ends with `done`, the lead applies it and writes the
   note, and nothing else has changed.
2. **Allowed stops and stated assumptions.** `stopping-for-the-user.md`, and
   the plan stops in `do-something-new`, `fetch-process-show` and
   `build-app`. The sample and the sketch still behave as before.
3. **The fetch flow.** `fetch-process-show`'s three branches after the first
   fetch, the chat-only section, and the worker's start. Depends on phase 1
   (the pass no longer waits on an approval) and phase 2.
4. **The sketch rule.** `after-a-sketch.md`, `build-app` steps 4 and 5,
   `update-app` step 1, and `do-something-new`'s loop.
5. **Small pieces.** The careful flow's approval wording and the New Tab
   starter.
6. **Validation and write-up.** Skill validation, changelog entries, the
   eval edit list and the suggested new tasks in the PR body, and the live
   runs.

## Testing strategy

### Automated

- `validate_skill.py --edited` on every skill touched, and
  `system/test_skills.py` for the cross-skill link rules (the two new shared
  references are linked from skills, never the reverse).
- The Getting Started frontend tests for the starter text.
- The changelog check.
- There is no unit test for the flow changes themselves: they are prose an
  agent follows. Their test is the evals and the live runs.

### Evals

- Run `time-to-mock` and `data-pipeline` on main and on this branch, Claude
  arm, once each. Compare time to the sketch and whether each task still
  completes.
- Expect `time-to-mock` to get faster (no plan stop). Its timing anchors are
  set to today's median and will need re-setting afterwards.
- The `harden` family is not run as a gate here: four of its tasks require
  the approvals this plan removes and will fail by design until edited.

Edits the existing tasks need (listed for their owners, not made here):

- `harden/hn-a-chore-skill-reuse` and `-full`: the client waits to send "Yes,
  approve it and save it." and stops only after sending it; the judge
  criterion `beh_approval_before_landing` requires a final approval to reach
  the client; the outline-approval lines; the README row.
- `harden/hn-b-repair-unsaved-work` and `-full`: outcome (4), `beh_polling`,
  `beh_tests_run_before_merge`, and the evidence command that looks for a
  consumed `final-creation` report.
- `harden/hn-f-data-skill-sample`: the outcome and three criteria assume a
  confirmed sample, then a pass, then a final approval
  (`beh_keeps_confirmed`, `beh_migration_reconfirm`, `beh_nointerrupt`).
- `harden/hn-g-update-hand-work`: "Both gates went to the client".
- `harden/README.md`: the approval and outline rows.
- `data-pipeline/project-roadmap`: step 1's client pushes back on layout
  "until the layout is clear", which now leads into the real build; step 2's
  literal "The sketch is right, go ahead and build it for real now" assumes it
  has not.
- `data-pipeline/roadmap-from-*` (four tasks, edited together): the literal
  "Please go ahead and finalize it now" assumes no worker has started.
- `time-to-mock` (three tasks): the timing anchors.

Suggested new tasks, to be agreed with the eval owners and built afterwards:

- Confident fetch from a documented source: no sample asked, sketch on real
  data, worker launched before the user's first reply.
- Content doubt: sketch plus exactly one question.
- Shape doubt: a question or short sample before any sketch.
- Sketch reply that is only colors and layout: the next thing shown is the
  real app with the change in it.
- Sketch reply adding a multi-step interaction (compose, review, send):
  another sketch round, nothing sent.
- Sketch reply adding a plain button with an effect on a real service (move
  to trash): the next thing shown is the real app with the button in it.
- Added criteria on existing tasks: no plan stop on the small `build-app`
  tasks; the one-line note and the undo offer on `hn-b` and `hn-d`.

### Live runs in a dev workspace

A ladder, cheapest high-signal check first. All on Claude; the last on Codex.
Each is checked by reading the chat against "Expected behavior".

1. A small change to an existing app, then its background pass: the pass ends
   with no approval asked, a one-line note, and an undo offer only if
   something visible changed.
2. A one-sentence app ask: no plan stop, the assumptions line, one sketch.
   Reply with a color and a layout change: the next thing shown is the real
   app with both in it.
3. The same, replying with a plain button that acts on a real service: the
   real app, with the button. Then replying with a multi-step flow (compose,
   review, send): a second sketch, nothing sent.
4. A dashboard over a connected service: no sample in chat, the sketch shows
   real records, the message about it names nothing the user did not ask
   for, a worker is running before the first reply, and after "Looks good,
   build it" the app appears reading the pipeline's output.
5. An ask where the right records are unclear: a question or a short sample
   before any sketch, and no worker until it is answered.
6. A digest in chat: the result is delivered with no sample to confirm, and
   no worker starts unasked.
7. An existing app: a restyle gets a preview, a requested tweak changes the
   preview, and the app changes only on a yes; a new capability goes live.
8. A change to the desktop: the preview asks for approval once per round, and
   the checks still run before go-live.
9. A heal, and a skill from a finished turn (the up-front yes is asked, the
   final approval is not).
10. Codex: step 4 end to end.

Stop after step 4 if anything basic is wrong, and fix before continuing.

### Hands-on

- The owner uses each flow as a user would and judges whether it feels right.

## Open questions

Unresolved in this plan:

- **The worker judges what the user will notice.** The note depends on the
  worker's `User will notice:` line being honest and complete. Watch for
  under-reporting in the live runs; if it happens, the lead may need to read
  the diff itself for visible changes.
- **The retention hold needs the lead to look at live data.** The worker
  reports the store and the bound; the lead has to work out whether records
  beyond it exist now. This may be awkward for a store with no obvious date
  field. Expected to be rare.
- **Putting a pass back after later work.** If more changes landed on top of
  an applied pass, a clean revert may not be possible. The plan has the agent
  say so and offer to change it forward. Whether that is good enough is
  untested.
- **A worker started for an ask that goes nowhere.** About 1 in 9 first
  sketches never got a reply. Those now cost a worker run. Accepted, but
  worth measuring once this is live.
- **Leads forward outlines they should answer.** Today's guide already says
  to answer an outline yourself by default, and leads still took 18 of 24 to
  the user. The reworded rule has to hold where the old one did not; check it
  in live run 4.

Follow-ups to file as tickets when the PR goes up:

- Apply look-only changes to the desktop and chat right after approval, with
  the thorough checks afterwards.
- The careful flow's long waits: checks slowed or killed by memory pressure,
  and another chat holding the desktop or chat for editing.
- The New Tab starter still opens with "help me work out what it should do",
  which draws a question-only reply; 20 of 41 such chats ended there.
- Build the suggested eval tasks and make the listed edits, with the eval
  owners.
- Re-run the transcript analysis after release to compare stops and
  abandonment per gate.
