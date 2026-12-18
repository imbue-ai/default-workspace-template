# Streamline the build flows

The flows an agent follows to make something new (`do-something-new`,
`fetch-process-show`, `build-app`), to change an existing app (`update-app`),
and to finish a background pass (`crystallize-creation`, `update-creation`,
`heal-creation`) stop and wait for the user more often than the user needs,
and a new app waits on a yes before any of it is built for real. This plan
removes the stops that do not earn their keep, and has a background worker
build the real app while the user is still looking at the sketch. The
evidence is in `findings.md` beside this file.

**How the build is joined changed after the first live runs.** Where this plan
has the lead wire the page to the real routes in a side checkout, check the
joined app itself, and write the contract before the worker is launched, the
flow as built follows `findings.md` ("The join made mechanical"): the sketch's
page calls the contract's routes from the start, one command merges, checks
and swaps, and the worker is launched before the contract is written. The
`build-app` skill and its references are the current description.

## Refined prompt

let's spec out the improved flow, i think. assuming there are open questions here.

* Before the first thing the user sees, the agent stops only for: access only the user can grant, which account or source when the result changes with the one used, spend or a long metered run, anything outward-facing or destructive on real accounts, and an ask whose core is ambiguous. Everything else is a stated assumption and the agent keeps going.
* That list of allowed stops lives once, in a shared reference the flow skills link; it is not made a workspace-wide rule.
* The agent states its assumptions twice: one line before its first step of visible progress, worded as its own choice and inviting a correction, and the ones that shaped the sketch again (three at most) in the message that presents it.
* When the agent doubts the content of fetched data (categorization, filtering) but the shape is right, it goes straight to the sketch on real data and asks one targeted question alongside it.
* When the agent doubts the fundamental shape of the data, it stops before any sketch and before any worker starts: one question in the user's terms when the doubt fits in a sentence, a short inline sample with that question when the user has to see records to judge.
* A data ask with no web view (a digest, a list in chat) is delivered as its result, with no sample to confirm first. A sample comes first only when the full set is a spend or a long metered run. No worker starts for it; if the user will want it again, the offer to make it reusable is `crystallize-creation`'s.
* A new app is built for real by a background worker from the start, while the lead draws the sketch and takes the user's reactions to it. Waiting for a yes before building is dropped: sketch feedback that undoes the build is rare, and the wait strands people on sketches.
* A new wrapper command scaffolds the app, commits, launches the build worker in the background and arms the lead's wait; the scaffold command itself is unchanged.
* The contract is prose in the worker's brief for now (routes and record shapes), the sketch keeps made-up data in the page, and the lead wires the page to the routes at merge. Stub routes that the sketch's page calls are a follow-up, to be evaluated.
* The worker owns the server side and storage, the lead owns the page, and neither edits the other's files.
* The build worker runs on the same model as the chat.
* The worker reports each departure from the contract as it makes it, in a report that does not stop it, and lists them all again when it finishes.
* When it presents the sketch, the lead says in one line, in the ask's terms, that the real version is being built and will take the sketch's place when ready. For a held app it adds that the user stays on the sketch until they say to switch, and why.
* The skill says nothing about a user who asks to skip the sketch; the agent decides.
* Every change the user asks for goes into the sketch right away, and to the worker if it changes the contract. Sketch rounds end when the real app replaces the sketch.
* A sketch with no worker behind it (a design-first ask, or the throwaway version in `do-something-new`) follows a different rule: a yes builds the real thing, a small change on its own gets the question "build for real or keep sketching?", and a big change gets another sketch.
* The lead forwards feedback that changes the contract to the worker as it arrives, and never forwards cosmetic or layout feedback.
* The sketch's accept button says "Looks good".
* The sketch's window keeps its place through every round (the rebuilding state), and gains two states: one for the time between the user accepting the sketch and the real app being ready, and one for a real app that is ready but held.
* In the first, the avatar, working, takes the place of the sketch and "Finalizing your app" takes the place of the buttons. If neither the lead nor the worker is working before the app is real, the window says it stopped and offers a button back to the chat.
* A design-first sketch shows the same finalizing state while the lead builds the real app after the yes.
* Once the user has accepted and the lead has nothing else to do, it wires the page to the real routes in a side checkout, against the written contract, after checking with the worker that nothing in the contract changed. The worker finishing then needs only a merge and a check.
* When the real app is ready and the user has not answered the sketch, the lead swaps it in unprompted, unless it would act on the user's real accounts (send, post, delete); then it says the app is ready and waits.
* The same holds after change requests with no yes: an app that is not held replaces its sketch as soon as it is ready with everything asked so far in it. A yes only moves the window to finalizing sooner. After the swap the lead says the user can still ask for changes.
* In the held case the window says "Ready when you are" with a button "Use the real app", and a reply in chat works too.
* In the held case the real app is prepared on the side: merged, wired and checked in a side checkout while the running app keeps serving the sketch. The switch is a merge and a restart, about 10 seconds in the finalizing state.
* For now the real app opens as its own window beside the chat and the sketch's window closes. Taking the sketch window's place, perhaps with an animation, is a follow-up.
* The worker is restarted with a new brief only when most of the contract is thrown away; any smaller change is an amendment to the running worker.
* A build worker that gets stuck or dies is restarted once; if that fails, the lead finishes the build itself.
* When the user drops the idea, the worker is stopped and its work discarded. The lead offers to remove the sketch app, and removes it without asking when it is clear the user does not want it.
* An app over fetched data gets the same single build worker, which makes a re-runnable, unhardened fetch entry point from the lead's staged scripts and builds the backend that reads it; hardening later covers both. If a worker is already running on the data when it turns out there will be an app, it is stopped and the build worker is pointed at its work as a reference.
* The fetch entry point lives inside the app's own package; hardening extracts it into a skill only if something else needs to run it.
* When the real processing is metered, the worker surfaces the spend question without stopping: it builds everything and runs the metered step on the sample only until the user says yes.
* The spend question reaches the user as soon as the worker has an estimate, even while they are still looking at the sketch. Until it is answered the app is held on the sketch, like an app that acts on real accounts.
* When the user explicitly asks to see a design before anything is built, no worker starts, and on their yes the lead builds it itself.
* The agent asks whether the working app is right before any hardening pass starts. Hardening is a fresh worker, started on that yes or by the Caretaker later; the build worker is destroyed once its work is merged.
* The lead records which requirements changed after the build started. When that list is not empty, the hardening pass asks what it would have built had it known all of them from the start, and may replace the structure.
* That record lives under `data/.state/`, beside the Caretaker's per-creation hardening record, and its contents go into the worker's task when a hardening pass starts. It uses a file name the Caretaker work (#1491) does not, with no code dependency on it.
* When a background pass finishes, the final approval goes away for update, heal, and every crystallized skill, including one from a finished turn, whose up-front yes before launch stays and covers it. The outline still goes to the lead, which answers it quietly from what it knows; it reaches the user only where it carries a spend estimate. The emergent-update design approval reaches the user only when the change has a user-facing effect.
* A finished pass is applied without being held, including behaviour or storage changes that go beyond what the user asked for; each such extra is named in the one line. The one held case is a pass that would lose something the user has and could not make again.
* A worker's open decisions no longer wait for an approval: it picks what it would recommend, the pass is applied, and the note names the choice with the alternative on offer. A decision blocks only when choosing wrong cannot be put back later (data lost, something sent, money spent) or the worker cannot name an option it would recommend.
* The one-line note offers to put things back only when the pass changed something the user can see or use differently.
* When the original ask named several pieces, the agent still asks before building each further piece.
* The New Tab "Build a new app" starter prompt becomes "I want to build a new app. Help me work out what it should do and then build it for me".
* A preview of a change to an existing ordinary app keeps its own rule. Each change the user asks for goes into the preview, and the real app changes only on their yes. The preview is already the change built, so another round costs no more than applying it, and the app it would replace is one the user relies on.
* A change to an existing app gets a preview first when it is a meaningful shift in look and feel, when it is costly to redo if wrong, or when it adds an interaction worth trying before it is built; a new capability on its own no longer means a preview.
* The careful flow for the workspace's own desktop and chat keeps its order: thorough background checks, then go-live. Applying look-only changes before the checks is a later follow-up.
* In the careful flow an explicit yes stays the bar for a preview, asked at most once per round, and a clear "it works" or "amazing" counts as that yes.
* Nothing in the careful flow's apply path or rollback banner changes in this work.
* The plan carries the handful of numbers each decision rests on in its Overview, and a short findings file beside it holds the per-gate tables, the timings and the caveats, with no user content.
* The follow-ups this surfaced are listed in the plan's Open questions. The new ones go into one Linear ticket with a section each, shown to the owner before it is filed when the PR goes up.
* Acceptance is: eval runs before and after on `time-to-mock` and `data-pipeline`; a timing table (ask to sketch, ask to real app on screen) before and after, for one small app and one dashboard, three runs each, with no fixed target; a live run of every flow in a dev workspace on Claude, plus one end-to-end pass on Codex as a smoke check; and your own hands-on pass.
* New eval tasks for the gaps are a suggested list in the spec and PR body, built later after discussion with Maciek and Nayana.
* The edits the existing eval tasks need are listed in the spec and PR body, not made in this work.
* "Two plausible accounts, one blocking question" gets no dedicated test.
* The plan file lives in the template at `docs/system/blueprint/<slug>/`.
* The stops, the fetch flow's doubts, the finished-pass rules, the preview rules and the New Tab starter have landed. The build worker lands as one PR on a branch with the preview window's rebuilding state (#1510) merged in, stacked on the worker-launch speed work and landing after it.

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
- **Waiting for a yes on the sketch strands people, and protects little.** Of
  103 app-only chats that reached a sketch, 31 ended with the sketch still
  waiting and 55 got a working app. Feedback that changes what the app stores
  or who shares it came up in 6 of 186 chats at the sketch, and in 5 after the
  real app existed, so the wait does not prevent that rework. The real build
  therefore starts with the sketch, not after it.
- **A worker does the real build, so the lead stays free.** A quarter of
  first replies to a sketch arrive within 69 seconds. A lead building the app
  itself is busy for longer than that (92 seconds for a small app in one
  measured run), so the reply or the build has to wait. A worker has neither
  wait, and the chat stays responsive.
- **This depends on a cheap launch.** Launching a worker took 61 seconds on an
  idle workspace, and a backend-only worker took 3m49s where a lead built the
  whole app in 92 seconds. Most of that gap is avoidable (a hand-written check
  that hung for 130 seconds, environments rebuilt for every worker). The
  worker-launch speed work removes it, and this flow lands after it.
- **The real app arrives on its own.** When it is ready it replaces the
  sketch, whether or not the user said yes, with everything they asked for in
  it. Only an app that would act on the user's real accounts, or whose spend
  is unanswered, waits for them.
- **A quick build can leave a naive structure, and hardening may fix it.**
  The lead records what changed after the build started. A hardening pass
  that sees changes asks what it would have built knowing all of them, and
  may replace the structure while keeping behaviour and stored records.
- **Nobody rejects finished background work.** Of 71 final approvals, none
  was rejected in 51 replies, a quarter waited over 3 hours, and 6 were never
  answered, so that work was never applied. The approval goes away.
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
  (MIND-695), and how a sketch looks (MIND-828).
- **Mostly prose, with three pieces of code.** The gates live in skill and
  reference text. The code is the wrapper command that starts a build, the
  sketch window's new states, and the New Tab starter prompt.

## Expected behavior

### Before the first thing the user sees

- The agent stops and waits only for one of five reasons:
  - access only the user can grant (a permission card, a sign-in, a key, a
    file to upload);
  - which account or source, when the result changes with the one used.
    Using all of them is a choice that needs asking too, unless the ask
    implies all;
  - spend or a long metered run (the cost gate, whose estimate covers the
    use the user asked for, not a schedule or refresh rate nobody asked for);
  - anything outward-facing or destructive on the user's real accounts;
  - an ask whose core is ambiguous, where the agent cannot name a sensible
    default reading.
- Nothing else stops it. There is no "here is the plan, go ahead?".
- Before its first step of visible progress, the agent says its assumptions
  in one line, worded as its own choice and inviting a correction ("I'm
  building this for just you, starting empty; say if that's wrong").
- When it presents the sketch, it repeats the assumptions that shaped what is
  on screen, three at most.
- A blocking question is one question, in the user's terms.

### A new app: the first turn

- The lead decides what blocks, says its assumptions, and picks the name and
  icon.
- It writes the contract: the routes the app will serve and the shape of each
  record, and for fetched data where the staged fetch scripts and the sample
  are.
- One command then scaffolds the app, commits it, launches the build worker
  in the background and arms the lead's wait for the worker's reports.
- The lead draws the sketch while the launch runs, and shows it. Showing the
  sketch ends the turn.
- The message that presents the sketch carries:
  - what is made up and what is not built yet;
  - the assumptions that shaped it, three at most;
  - one line, in the ask's terms, saying the real version is being built and
    will take the sketch's place when it is ready ("While you look at this,
    I'm building the real version; it will take this sketch's place when
    it's ready");
  - for a held app, that they stay on the sketch until they say to switch,
    and why ("It sends real email, so I'll keep you on the sketch until you
    say to switch");
  - the one question, when `fetch-process-show` handed over a content doubt.
- The sketch's buttons are "Looks good" and "Request changes".
- The worker, and anything else in the background, is never described as a
  feature of its own, and nothing the user did not ask for is mentioned.
- The skill has no rule for a user who asks to skip the sketch. The agent
  decides what to do.

### Reactions to the sketch

- Every change the user asks for goes into the sketch right away. The window
  keeps its place and shows the avatar working until the round is ready.
- A change to the contract (what is stored, a new route, a new source) is
  also sent to the worker as it arrives, and recorded as a requirement that
  changed after the build started.
- Colors, fonts, wording and layout are never sent to the worker.
- When most of the contract is thrown away (a different kind of app, a
  different main screen), the worker is stopped and a new one is launched
  with a new brief. The old worker's work is kept as a reference for the new
  one. Anything smaller is an amendment to the running worker.
- "Looks good", by button or in words, before the real app is ready puts the
  window into the finalizing state.
- A reply that neither approves nor asks for a change is answered. Nothing
  else is needed: the real app is on its way either way.
- There is no question about whether to build for real, and no limit on
  rounds. Sketch rounds end when the real app replaces the sketch.
- When the user drops the idea, the worker is stopped and its work discarded.
  The lead offers to remove the sketch app, and removes it without asking
  when it is clear the user does not want it.

### While the worker builds

- Once the user has accepted and the lead has nothing else to do, it prepares
  the real page:
  - it checks with the worker's reports that nothing in the contract changed;
  - it wires the page to the real routes in a side checkout, against the
    written contract.
- The running app keeps serving the sketch untouched the whole time.
- A departure from the contract reaches the lead in a report that does not
  stop the worker. The lead adjusts the page to it.
- A worker's question reaches the lead as a gate. The lead answers it from
  what it knows, and takes it to the user only when it cannot.
- A worker that gets stuck or dies is restarted once. If that fails, the lead
  finishes the build itself from whatever the worker committed. The user is
  not asked.

### When the real app is ready

- The worker commits and reports that it is done, listing the routes, every
  departure from the contract, and the choices it made.
- The lead joins the build in the side checkout: it merges the worker's
  branch, wires the page if it has not yet, and checks the app there on a
  private copy.
- **Not held.** The real app replaces the sketch at once:
  - whether or not the user said yes, and whether or not they asked for
    changes first;
  - with everything they asked for so far in it;
  - as its own window beside the chat, with the sketch's window closing.
- The lead then says, in one message: what the app now does for real, that
  they can still ask for changes, and asks whether it is right. It sends a
  notification, since the user may have walked away.
- **Held.** An app is held when it would act on the user's real accounts
  (send, post, delete), or when its spend question is unanswered. Then:
  - the real app is prepared on the side, merged, wired and checked, while
    the running app keeps serving the sketch;
  - the window says "Ready when you are" with a button "Use the real app";
  - the lead says it is ready and waits. A reply in chat works as well as
    the button;
  - a change asked for meanwhile goes into the sketch and into the prepared
    app;
  - on the switch the window shows the finalizing state for about 10
    seconds, the time a merge and a restart take.
- The swap happens between turns, never in the middle of answering the user.
- After the real app has replaced the sketch, a change is an ordinary change
  to an existing app.
- The build worker is destroyed once its work is merged.

### The sketch's window

- The window is the frame titled "UI Preview · <app>". It never closes
  between rounds.
- Its states:

  | State                | What the window shows                                                 |
  | -------------------- | --------------------------------------------------------------------- |
  | Ready                | The sketch, with "Looks good" and "Request changes"                   |
  | Rebuilding           | The avatar working, and "Rebuilding based on your feedback"           |
  | Finalizing           | The avatar working, and "Finalizing your app"                         |
  | Real app ready, held | The sketch, with "Ready when you are" and a button "Use the real app" |
  | Stopped              | That the work stopped, with a button back to the chat                 |

- Finalizing lasts while the lead or the worker is working. It turns into
  stopped only when neither is, before the app is real.
- When the real app opens, the sketch's window closes.

### The build worker

- It builds the server side and storage to the contract, and for fetched data
  the fetch entry point. It never edits the page.
- It is the quick build, not the hardening pass: no new test files, no full
  suite, no review gates.
- It checks its work once, on a private copy of the app booted from its own
  checkout, and runs the app's existing tests.
- It decides and reports. It stops with a question only when a wrong choice
  cannot be put back, or it cannot name an option it would recommend.
- It runs on the same model as the chat.

### An app over fetched data

- The lead connects, fetches a real slice, and processes it, as today. The
  slice is saved as the sample, with each record's raw payload and a
  reference to its source.
- With no specific doubt about the data, it goes straight to the app: the
  sketch renders the real slice. It does not paste a sample into the chat and
  does not ask the user to confirm the data first.
- With a doubt about the **content** (which records belong, how they are
  categorized), it still goes to the sketch, and asks one targeted question
  in the message that presents it. If they accept without answering, the
  agent's default stands.
- With a doubt about the **fundamental shape** (it may be fetching the wrong
  kind of thing), it stops before any sketch and before any worker starts. It
  asks one question when the doubt fits in a sentence, and shows a short
  inline sample with that question when the user has to see records to judge.
- The sketch covers every kind of record the ask involves. A kind with no
  real example is shown with a made-up one and said to be made up.
- There is one worker. It turns the lead's staged fetch scripts into an entry
  point anyone can run again, and builds the backend that reads its output.
- The fetch entry point lives inside the app's own package. It is not a
  separate skill, and it is unhardened until the hardening pass.
- When the real processing is metered (an AI call per record, a paid API):
  - the worker builds everything and runs the metered step on the sample
    only;
  - its estimate reaches the lead in a report that does not stop it;
  - the lead asks the user right away, even while they are looking at the
    sketch;
  - the app is held on the sketch until they answer, and the full run
    happens on their yes.
- A reaction that changes what is fetched or how it is processed is a change
  to the contract, and goes to the worker.
- When a worker is already running on the data and it turns out there will
  be an app, that worker is stopped, and the build worker is pointed at its
  work as a reference.

### Fetching data with no web view

- A digest, a summary or a list delivered in chat is delivered as the
  result, with the assumptions that shaped it. There is no sample to confirm
  first: feedback changes the result.
- A sample comes first only when the full set is a spend or a long metered
  run, which is a reason to stop of its own.
- No worker starts for it. If the user will want the result again,
  `crystallize-creation` offers to make it reusable.

### A sketch with nothing being built behind it

- This covers a user who explicitly asks to see a design before anything is
  built, and the throwaway version in `do-something-new`'s "neither flow
  fits" loop.
- No worker starts. The first sketch waits for the user's reaction.
- What each reaction gets:

  | Their reaction                                       | What the agent does                                                    |
  | ---------------------------------------------------- | ---------------------------------------------------------------------- |
  | A yes: the sketch's button, "looks good", "go ahead" | Builds the real thing.                                                 |
  | A yes with a small change                            | Builds the real thing, with the change in it.                          |
  | A small change on its own                            | Changes nothing yet. Asks whether to build for real or keep sketching. |
  | A big change, with or without a yes                  | Shows another sketch, with the change in it.                           |

- A change is big when it redirects the basic idea, changes something costly
  to rebuild that the agent cannot pin down from what they said, or adds an
  interaction whose own look and behaviour are in question. Every other
  change is small.
- If they choose to keep sketching, later small changes go straight into the
  next sketch, and the agent recommends the real build more strongly each
  round.
- On the yes the lead builds the real thing itself. For an app, the window
  shows the finalizing state until the real app opens.

### After the real app is shown

- The agent asks whether the working app is right before any hardening pass
  starts.
- On the yes, hardening is a fresh worker. If the yes never comes, the
  Caretaker starts it later (MIND-695).
- The lead has kept a record of each requirement that changed after the
  build started, in the user's terms. Its contents go into the hardening
  worker's task.
- When that list is not empty, the hardening worker asks what it would have
  built had it known all of them from the start, and may replace the
  structure. It must keep the app's behaviour and every stored record, and
  test any change to stored data on a copy first.
- The pass covers the fetch entry point with the app. It moves the fetch into
  a skill of its own only if something else needs to run it.
- The record is cleared when the pass is applied.

### Changing an existing ordinary app

- A change gets a preview first only when it is a meaningful shift in look
  and feel, costly to redo if wrong, or adds an interaction worth trying
  before it is built.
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
- If the worker made a choice the user could see or would want reversed, the
  line names the choice and the alternative. Build choices are not listed.
- A pass that changed nothing the user would notice says only that the thing
  is now tested and sturdier, with no undo offer.
- One case is held: applying the pass would lose something the user has and
  could not make again, at once or on the next run (a new retention limit, a
  cleanup, a rerun that overwrites a hand-written file). The agent asks
  before applying. A rewrite that keeps every value, and output the creation
  makes again from records it keeps, are not losses.
- A store that is the user's only copy gets no deleting limit. The worker
  bounds what surrounds it and records how it grows.
- The outline a worker writes before building still goes to the lead, and
  the worker still waits for the answer. The lead answers it without
  involving the user.
- The outline reaches the user in two cases only: it carries a spend or
  long-run estimate the user will incur, or it is an update whose design
  nobody discussed and which changes what the user sees or what the thing
  does. A question only the user can answer is asked on its own, in one
  line, not by forwarding the outline.
- A worker with an open decision picks the option it would recommend and
  carries on. It stops with a question only when a wrong choice cannot be put
  back (data lost, something sent, money spent) or it cannot name an option it
  would recommend.
- A skill made from a finished turn is still never started without the user's
  yes. That yes covers the finished result.

### Unchanged on purpose

- The agent asks before building each further piece, even when the original
  ask named several. The build worker builds the first piece only.
- The cost gate for metered steps, apart from what its estimate covers and
  how it reaches the user.
- Auth is validated before anything else, and a permission card is a normal
  part of the flow.
- Wrapping an existing third-party server starts no worker.

### The New Tab starter

- The "Build a new app" tile seeds: "I want to build a new app. Help me work
  out what it should do and then build it for me".
- The tile's description drops "one stage at a time".

## Implementation plan

Paths are in this repository. Every edited skill must pass
`validate_skill.py --edited`. Items marked **(landed)** are on `main`; they
stay listed so the plan reads whole, and are changed again only where a
later bullet says so.

### Shared references for stopping and for sketches

- **`.agents/shared/references/stopping-for-the-user.md`** (landed)
  - The five allowed stops, each with one example in the user's terms.
  - "Everything else is a stated assumption": the line before the first step
    of visible progress, and the repeat (three at most) with the first
    result.
  - How to word a blocking question, and what is not a reason to stop.
  - Add: a spend estimate that arrives from a build worker while a sketch is
    up is asked at once, not saved for later.
- **`.agents/shared/references/after-a-sketch.md`** (rewritten)
  - Opens by sorting the three cases: a sketch of something new with the
    real thing being built behind it; a sketch of something new with nothing
    behind it; a preview of a change to something the user already has.
  - "Showing a sketch ends the turn. Never build behind it yourself": the
    worker builds, the lead stays free for the user.
  - **Being built behind it.** Every change goes into the sketch at once; a
    change to the contract also goes to the worker; no build-or-sketch
    question; a yes moves the window to finalizing; the real thing replaces
    the sketch when ready unless it is held; a reply that is neither is
    answered.
  - **Nothing behind it.** The lookup by kind of reaction, the test for a
    big change with its three kinds and two examples, the question for a
    small change with its example line, and the stronger recommendation each
    further round.
  - **A change to something they already have.** Changes go into the
    preview, and only a yes applies it.
  - "A sketch or real, never a mix" stays: the user sees the sketch or the
    real app, and a preview is never applied in part.
  - Linked from `build-app`, `update-app` and `do-something-new`.

### `build-app`

- **`.agents/skills/build-app/SKILL.md`**
  - Standing instructions:
    - "Building an app is a live loop": the lead draws the sketch and takes
      reactions while a background worker builds the real app; thorough
      testing stays with the later hardening pass.
    - Replace "Build nothing real before the user has accepted the sketch"
      with: the lead builds nothing real behind the sketch itself; the
      worker does, in its own checkout.
    - New: the lead owns the page and the worker owns the server side and
      storage; neither edits the other's files.
    - New: a design-first ask starts no worker.
    - "A mock is shown only inside the mock frame": the frame's states, and
      that the window is never closed between rounds or while finalizing.
    - "Data from outside goes through `fetch-process-show` first": it hands
      over the sample and the staged fetch scripts.
  - Steps list becomes:
    1. Decide what blocks.
    2. Choose the path, the name and the icon, and write the contract.
    3. Start the build (scaffold, commit, launch the worker).
    4. Show a sketch. *Ends the turn.*
    5. Take reactions while the worker builds.
    6. Join the build and go real.
    7. Ask whether the working app is right. *Ends the turn.*
    8. Hand off to the hardening pass, on the user's yes.
  - Step 2 gains the contract: what it holds, and that it is written before
    anything is scaffolded. Detail in `references/the-contract.md`.
  - Step 3 is one `app_build.py start` call. It keeps the pointers the
    scaffold step has today (`scaffold-output.md`, `link-new-app.md`). A
    design-first ask and the wrap path call the scaffold command alone.
  - Step 4 keeps the check-then-frame call and "do not test the mock
    yourself". Its message gains the line about the real version and the
    held line; the pointer to the buttons names "Looks good".
  - Step 5 sends the lead to `after-a-sketch.md` before acting on any
    reaction, and to `references/leading-the-build.md` for amendments, a
    restart, a worker's reports, and a dropped idea.
  - Step 6 follows `references/leading-the-build.md`: the side checkout, the
    merge, the wiring, the check, then the swap or the hold.
  - Steps 7 and 8 are today's steps 6 and 7. Step 8's handoff names the
    changed-requirements record.
  - The design-first path is a short section: sketch, the nothing-behind-it
    rule, finalizing, then the lead builds the real app as step 5 does
    today.
- **`.agents/skills/build-app/references/the-contract.md`** (new)
  - What the contract holds: each route with what it takes and answers, each
    record's fields, where state is stored, and for fetched data the staged
    scripts' directory and the sample's shape.
  - How short it should be, with one worked example.
  - It is the worker's brief and the page's target. A change to it is an
    amendment, never a silent edit.
- **`.agents/skills/build-app/references/leading-the-build.md`** (new, the
  lead's side)
  - What a contract change is, and the `app_build.py amend` call that sends
    it to the worker and records it.
  - When to restart (most of the contract thrown away) and the
    `app_build.py relaunch` call; the old worker's branch is the new one's
    reference.
  - The worker's reports and what each needs: a contract departure (adjust
    the page), a spend estimate (ask the user at once, hold the app), a
    question (answer it, or ask the user), done, stuck.
  - Preparing the page early: only after the user has accepted, after
    reading the worker's departures, in the side checkout
    (`app_build.py side`).
  - Joining: merge the worker's branch in the side checkout, wire the page,
    check on a private copy, then `app_build.py go-real`.
  - Held or not: the test (acts on real accounts, or spend unanswered), the
    `mock_frame.py ready-to-switch` call, what to say, and applying a change
    to both the sketch and the prepared app meanwhile.
  - What to say after the swap: what is real, that changes are still
    welcome, and the question about whether it is right.
  - Stuck or dead: restart once (`lead-proxy/dead-worker-recovery.md`), then
    finish the build from the worker's commits.
  - A dropped idea: `app_build.py stop`, and removing the sketch app.
- **`.agents/skills/build-app/references/build-worker.md`** (new, the
  worker's side; the task file tells the worker to read it)
  - What it owns and what it never touches.
  - The quick build: no new test files, no full suite, no review gates.
  - Checking once from its own checkout with the private preview, and
    running the app's existing tests.
  - The fetch entry point for fetched data: inside the app's package,
    runnable again by hand and by the app, raw records and source references
    kept.
  - A metered step runs on the sample only; the estimate goes out in a
    report that does not stop the worker.
  - Reporting: each departure from the contract as it is made, and the
    `done` body (routes, departures, `Decisions made:`).
- **`.agents/skills/build-app/references/sketch-content.md`**
  - "What to tell the user" gains the line about the real version being
    built and the held line.
  - The sketch still holds no backend: made-up data, or the sample.
- **`.agents/skills/build-app/python/build_app_skill/app_build.py`** (new)
  - `start`: takes the scaffold command's arguments, the contract file, and
    optionally a staged-scripts directory and a reference worker. It runs the
    scaffold command, commits the app, writes the worker's task file from the
    brief template and the contract, starts `create_worker.py launch` in the
    background, and arms `create_worker.py await` as the lead's waiter.
  - `amend`: sends a contract change to the running worker
    (`create_worker.py reply`) and appends it to the changed-requirements
    record. With no worker running it only records.
  - `relaunch`: stops the worker, keeps its branch, and launches a new one
    whose task names that branch as a reference.
  - `side`: creates the side checkout for the app, or brings it up to date,
    merging the worker's branch once that is finished; prints its path.
  - `go-real`: merges the side checkout's branch into the live checkout,
    restarts the app, takes the frame down, opens the app's window, and
    destroys the worker.
  - `stop`: destroys the worker with its branch, and removes the side
    checkout.
  - The record is one JSON file per app under `data/.state/hardening/app/`,
    named so it cannot collide with the Caretaker's record there.
- **`.agents/skills/build-app/python/build_app_skill/app_build_test.py`**
  (new)
  - Unit tests against a fake runner, as `create_worker_test.py` does.
- **`.agents/skills/build-app/python/build_app_skill/mock_frame.py`** and
  **`mock_frame_test.py`**
  - New commands `finalizing` and `ready-to-switch`.
  - The accept button's label and the message it sends become "Looks good".
  - `ready-to-switch`'s button sends "Use the real app" to the chat that put
    the frame up.

### The sketch window

Built on the rebuilding state (#1510).

- **`.agents/shared/scripts/agents_shared/preview_frame.py`**,
  **`preview_wrapper_server.py`**, **`preview_wrapper_app.py`**
  - The frame-state record gains two phases, finalizing and real-app-ready.
  - A finalizing record names the lead's chat and the worker. The phase is
    finalizing while either is busy, and stopped when neither is.
  - The page shows "Finalizing your app" over the avatar, and "Ready when you
    are" with the "Use the real app" button over the sketch.
- **`.agents/shared/scripts/agents_shared/serve_isolated_instance_test.py`**,
  **`test_sketch_frame_page.py`**
  - Unit and browser tests for the two phases and the stopped case.
- **`.agents/shared/references/apps/mock-frame.md`**
  - The command table and the states table gain the two states; the "real
    build starts" row becomes "the real app is going live".
- **`docs/system/blueprint/desktop-interface/contracts.md`**,
  **`docs/system/design-system.md`**
  - The frame's new states, where they describe the frame.

### `fetch-process-show`

- **`.agents/skills/fetch-process-show/SKILL.md`**
  - Opening, "Clarify and scope", "Validate auth/latchkey first", "After the
    first fetch" and "A result with no web view" (landed).
  - "After the first fetch": for a result with a web view, hand
    `build-app` the sample and the staged scripts' directory. A shape doubt
    stops before any sketch and before any worker.
  - Remove "Start the pipeline worker". In its place, a short "The real
    build" section: `build-app`'s worker makes the fetch entry point and the
    backend; nothing here launches a worker.
  - Remove the special case for a user who has ruled a sketch out.
  - "Cost gate": the estimate comes from the build worker in a report that
    does not stop it; the lead asks at once and the app is held until the
    answer.
  - "Deliver surfaces": every surface renders the sample until the app's own
    fetch output replaces it. Drop the crystallized pipeline as the second
    source.
  - "Re-fetch while crystallize is running" becomes "A correction while the
    worker builds": a change to what is fetched or how it is processed is a
    contract change, sent with `app_build.py amend`.
  - New: when a worker is already running on the data and an app is now
    wanted, stop it and name its branch as the build worker's reference.
- **`.agents/skills/fetch-process-show/references/cost-gate.md`**
  - Where the estimate comes from in each flow, and that the build worker
    runs the metered step on the sample only until the yes.

### `do-something-new`

- **`.agents/skills/do-something-new/SKILL.md`**
  - Route for the hybrid: `fetch-process-show` fetches the data and hands
    `build-app` the slice and the staged scripts.
  - "Neither cleanly applies" loop: step 1 links
    `stopping-for-the-user.md` (landed); step 5 links `after-a-sketch.md`'s
    nothing-behind-it rule.

### `update-app`

- **`.agents/skills/update-app/SKILL.md`** (landed)
  - Step 1's larger-scope test, the link to `after-a-sketch.md`'s rule for a
    change to something the user already has, and
    `stopping-for-the-user.md`.
  - Check its `after-a-sketch.md` link still points at the right section
    after the rewrite.
- **`.agents/skills/update-app/references/critical-app.md`** (landed)
  - Ask for the confirmation at most once per round; a clear statement that
    the preview works or is liked is the confirmation.

### The hardening worker's guides

- **`.agents/skills/harden-worker/references/op-crystallize.md`**
  - The gates and the `done` body for a skill (landed).
  - The app shape: when the task lists requirements that changed after the
    build started, decide the structure as if all of them were known from
    the start. The worker may replace the structure. It keeps the behaviour
    and every stored record, tests a change to stored data on a copy, and
    says in `User will notice:` anything that differs.
  - With an empty list, the app shape is as today.
- **`.agents/skills/harden-worker/references/type-app.md`**
  - An app that fetches its own data: the fetch entry point is part of the
    app's pass and gets tests. It moves to a skill only when something other
    than the app needs to run it.
  - Name the private preview as the way to check an app from a worker's
    checkout, for every app and not only a critical one.
- **`.agents/skills/harden-worker/references/op-update.md`**,
  **`op-heal.md`**, **`harden-creation.md`**, **`data-and-storage.md`**,
  **`skill-outline-fields.md`**, **`.agents/skills/harden-worker/SKILL.md`**
  (landed)
  - No final gate; the `done` report's closing lines; the only-copy rule for
    stores.

### The lead's guides

- **`.agents/shared/references/worker-reporting.md`**
  - "`name: question` is valid on every run" and `Decisions made:` (landed).
  - Milestones: a build worker's `contract-change` and `spend-estimate`
    milestones carry a note, not a commit to merge.
- **`.agents/shared/references/lead-proxy/milestones.md`**
  - How a lead handles those two: read, act, re-arm the wait, merge nothing.
- **`.agents/shared/references/lead-proxy.md`** (landed)
  - Answering an outline, a question, and a terminal status.
  - Add the build worker's flow-specific names (worker name, task file,
    report paths) by pointing at `leading-the-build.md`.
- **`.agents/shared/references/harden-lead.md`**
  - "Before a merge", "Telling the user what changed" and "Putting an
    applied pass back" (landed).
  - "The task file": the lead copies the app's changed-requirements record
    into the task body, under its own heading, and says when there is none.
  - "Merge, then go live by type": clear the record once the pass is live.
- **`.agents/skills/crystallize-creation/SKILL.md`**
  - The gates, the checks before a merge, and the one-line note (landed).
  - Remove the row for an invocation by `fetch-process-show` with staged
    scripts, if nothing else uses it.
  - The `build-app` handoff: the task body names the app, says it may fetch
    its own data, and carries the changed-requirements record.
- **`.agents/skills/update-creation/SKILL.md`**,
  **`.agents/skills/heal-creation/SKILL.md`**,
  **`.agents/shared/references/harden-contention/takeover.md`** (landed)

### The New Tab starter (landed)

- **`system/apps/getting_started/frontend/src/views/startSomething.ts`**
  - The `build-app` option's `prompt` and `description`.

### This plan and its findings

- **`docs/system/blueprint/streamline-build-flows/findings.md`**
  - A section for the sketch cuts by app kind (how many chats ended on a
    sketch, how often feedback changed the stored data before and after the
    real app existed, how fast first replies arrive).
  - A section for the timings measured on a dev workspace: the launch by
    phase, a backend-only worker, and a lead building the whole app.

### Changelog

- `.agents/changelog/<branch>.md` (skills, shared references and scripts).
- `system/changelog/<branch>.md` (this plan, the findings, and the docs that
  describe the frame).

### Not edited

- `docs/system/specs/do-something-new-skill/concise.md` and
  `docs/system/specs/worker-gates-via-main/concise.md` describe the earlier
  design and stay as written.
- `scaffold_flask_lib.py`: the wrapper calls it unchanged.
- The apply path and the rollback banner.

## Implementation phases

Each phase leaves every flow working.

1. **Finished passes.** (Landed.) The worker's operation guides,
   `worker-reporting.md`, `lead-proxy.md`, and the three lead skills. A pass
   ends with `done`, and the lead applies it and writes the note.
2. **Allowed stops and stated assumptions.** (Landed.)
   `stopping-for-the-user.md`, and the plan stops in `do-something-new`,
   `fetch-process-show` and `build-app`.
3. **The fetch flow's doubts and the chat-only result.** (Landed.)
4. **Previews of existing apps, the careful flow's wording, the New Tab
   starter.** (Landed.)
5. **The sketch window's new states.** On top of the rebuilding state
   (#1510): the two phases in the frame's server and page, the two
   `mock_frame.py` commands, the button label, and their tests. Nothing
   calls the new commands yet.
6. **The build command.** `app_build.py` with its tests, on top of the
   worker-launch speed work. Nothing calls it yet.
7. **The build worker in `build-app`.** `the-contract.md`,
   `leading-the-build.md`, `build-worker.md`, the rewritten `SKILL.md` steps,
   `sketch-content.md`, the rewritten `after-a-sketch.md`, and the two
   milestone names. After this phase a new app with no outside data is built
   by a worker behind its sketch.
8. **Fetched data.** `fetch-process-show`'s hand-off, the cost gate's new
   route, `type-app.md`'s fetch entry point, and the crystallize hand-off.
   After this phase no early pipeline worker exists for an app.
9. **Hardening's second look.** The changed-requirements record in
   `harden-lead.md` and `crystallize-creation`, and the app shape in
   `op-crystallize.md`.
10. **Validation and write-up.** Skill validation, changelog entries, the
    findings sections, the eval edit list and suggested tasks in the PR
    body, the timing table, and the live runs.

Phases 5 to 10 land as one PR.

## Testing strategy

### Automated

- `validate_skill.py --edited` on every skill touched, and
  `system/test_skills.py` for the cross-skill link rules.
- `app_build_test.py`: each command against a fake runner. Cases to cover:
  - `start` commits before it launches, and arms the wait;
  - a failed scaffold launches nothing;
  - `amend` reaches the worker and appends to the record, and only records
    when no worker is running;
  - `relaunch` keeps the old branch and names it in the new task;
  - `go-real` refuses when the side checkout has not been checked;
  - `stop` leaves no worker, branch or side checkout behind.
- `mock_frame_test.py` and the frame's server tests: the two new phases, the
  stopped case when neither the lead nor the worker is busy, and the two
  buttons' messages.
- `test_sketch_frame_page.py` (browser): finalizing shows the avatar and its
  line with no buttons; real-app-ready shows the sketch with its line and
  button; a window opened in either state loads in that state.
- The changelog check.
- There is no unit test for the flow changes themselves: they are prose an
  agent follows. Their test is the evals and the live runs.

### Evals

- Run `time-to-mock` and `data-pipeline` on main and on this branch, Claude
  arm, once each. Compare whether each task still completes.
- `time-to-mock` asks for a design first, so it should start no worker and
  keep its timing.
- The `harden` family is not a gate here: several of its tasks assume
  approvals and a pipeline skill that this plan removes.

Edits the existing tasks need (listed for their owners, not made here):

- `harden/hn-a-chore-skill-reuse` and `-full`: the client waits to send "Yes,
  approve it and save it."; `beh_approval_before_landing`; the
  outline-approval lines; the README row.
- `harden/hn-b-repair-unsaved-work` and `-full`: outcome (4), `beh_polling`,
  `beh_tests_run_before_merge`, and the evidence command that looks for a
  consumed `final-creation` report.
- `harden/hn-f-data-skill-sample`: the outcome and three criteria assume a
  confirmed sample, then a pipeline pass, then a final approval. The fetch
  now lives in the app and is hardened with it.
- `harden/hn-e-new-app`: its client asks once for what is missing at the
  sketch; that change now goes into the sketch while a worker builds.
- `harden/hn-g-update-hand-work`: "Both gates went to the client".
- `harden/README.md`: the approval and outline rows.
- `data-pipeline/project-roadmap`: the literal "The sketch is right, go ahead
  and build it for real now" assumes nothing has been built yet.
- `data-pipeline/roadmap-from-*` (four tasks, edited together): the literal
  "Please go ahead and finalize it now", and any check that expects the
  pipeline as a skill of its own.
- `build-app` family: any process check on worker launches, since a worker
  now starts for every new app that is not design-first.
- `time-to-mock` (three tasks): confirm the anchors still hold.

Suggested new tasks, to be agreed with the eval owners and built afterwards:

- A small app: a worker is running before the user's first reply, and with
  no reply the real app replaces the sketch.
- A colour and layout reply: the change appears in the sketch, and the real
  app arrives with it.
- A reply that adds a stored field: the worker is told, and the real app has
  it.
- An app that sends email: it stays on the sketch until the user says to
  switch.
- A metered dashboard: the spend question arrives while the sketch is up,
  and nothing beyond the sample is processed before the yes.
- A design-first ask: no worker, and a small change gets the question.
- A redirect of the basic idea: the worker is restarted.
- Confident fetch, content doubt and shape doubt, as before.
- A restyle's preview, then a change request: the preview changes and the
  app does not, until a yes.
- A digest in chat: delivered with no sample to confirm, and no worker.

### Timing

- One small app and one dashboard, three runs each, on main and on this
  branch, in dev workspaces of the same size.
- Measured from the transcripts: ask to sketch on screen, and ask to real
  app on screen.
- Two reply patterns each: "Looks good" 60 seconds after the sketch, and no
  reply at all.
- No fixed target. The table goes in the PR body and the findings.

### Live runs in a dev workspace

A ladder, cheapest high-signal check first. All on Claude; the last on Codex.
Each is checked by reading the chat against "Expected behavior".

1. A one-sentence app ask, then no reply: the sketch appears with the line
   about the real version, a worker started before it, and the real app
   replaces the sketch unprompted with the "you can still ask for changes"
   message.
2. The same ask, replying with a colour and a layout change: the window
   shows rebuilding, the change is in the sketch, and the real app arrives
   with both in it.
3. The same, replying with a new stored field: the worker is amended, the
   record is written, and the real app has the field.
4. The same, pressing "Looks good" at once: the window shows "Finalizing
   your app", then the real app opens and the sketch's window closes.
5. An app that posts to a real service: it stays on the sketch, the window
   says "Ready when you are", and the button brings the real app up in about
   10 seconds.
6. A redirect of the basic idea: the worker is restarted, and the new one's
   task names the old branch.
7. A dashboard over a connected service: no sample in chat, the sketch shows
   real records, one worker, the fetch lives in the app, and the real app
   reads fresh data.
8. A dashboard whose processing is metered: the spend question arrives while
   the sketch is up, only the sample is processed, and the app is held until
   the answer.
9. A design-first ask: no worker; a small change gets the question; on the
   yes the lead builds it, with the window finalizing meanwhile.
10. The worker killed mid-build: restarted once. Killed again: the lead
    finishes the build.
11. The idea dropped mid-build: no worker, branch or side checkout left, and
    the sketch app removed.
12. A yes to the working app from run 3: the hardening task carries the
    changed requirement, and the app keeps its records through the pass.
13. One finished pass, one preview of a change to an existing app, and one
    desktop change, as smoke checks that the landed flows still hold.
14. Codex: run 7 end to end.

Stop after run 4 if anything basic is wrong, and fix before continuing.

### Hands-on

- The owner uses each flow as a user would and judges whether it feels right.

## Open questions

Unresolved in this plan:

- **The contract is written before the sketch is drawn.** In the one test
  run, a brief written without the sketch in view missed a field the sketch
  had. The lead writes both here, but a change it makes while drawing has to
  reach the worker. Watch for drift in live runs 2 and 3.
- **Prose contract or stub routes.** Settled after the first live runs: the
  sketch's page calls the contract's routes and a sketch-only script answers
  them, so the join is a merge (`findings.md`, "The join made mechanical").
- **Notes ride on milestones.** A milestone today names a commit the lead
  may merge early. A contract departure and a spend estimate are notes with
  nothing to merge. If leads try to merge them, they need a report type of
  their own.
- **Is "acts on real accounts" judged well?** An app held when it need not
  be costs one more press. An app not held when it should be puts a live
  send button in front of someone who thought it was a sketch. Check in live
  run 5 and in evals.
- **A swap while the user is using the sketch.** The real app replaces the
  sketch between turns, but the user may be clicking around in it at that
  moment. Whether that jars is for the hands-on pass.
- **A worker for an ask that goes nowhere.** About 1 in 9 first sketches
  never got a reply. Each now costs a worker's usage and memory. Accepted,
  and nothing gates a launch on memory or remaining usage; worth measuring.
- **The second look is applied without approval.** A hardening pass that
  replaces an app's structure is a bigger change than the passes nobody
  rejected. It rests on the worker keeping behaviour and records, and on its
  `User will notice:` line being honest.
- **The record depends on the lead writing it.** A contract change made
  without `app_build.py amend` is invisible to hardening. The command is the
  only sanctioned way to send one, which is the guard.
- **Joining while other chats commit.** The worker's branch is merged into
  the live checkout, which other chats commit to. The page's files and the
  routes are in different files, so a conflict should be rare; untested with
  busy neighbours.
- **The numbers assume the launch gets cheap.** The comparison in the
  Overview holds only once the worker-launch speed work lands.
- **The worker judges what the user will notice**, **the hold needs the lead
  to look at live data**, **putting a pass back after later work**, and
  **leads forwarding outlines they should answer** remain open from the
  finished-pass work.

Follow-ups, to go into one Linear ticket with a section each when the PR goes
up:

- Stub routes the sketch's page calls, in place of a prose-only contract
  (done, MIND-967).
- The real app taking the sketch window's place, perhaps with an animation
  (MIND-968).
- Measuring what workers started for abandoned asks cost, and whether a launch
  should hold back when memory or usage is short (MIND-968).
- The time the sketch turn itself spends on the icon and on progress calls.
- Starting a worker from a saved session that has already read its guides
  (MIND-969).

Already filed:

- MIND-934: look-only desktop and chat changes applied right after approval,
  the careful flow's long waits, the starter's wording, and re-running the
  transcript analysis after release.
- MIND-935: the eval task edits and new tasks, with the eval owners.
