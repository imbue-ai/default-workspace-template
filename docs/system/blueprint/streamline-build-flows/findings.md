# Findings: where the build flows stop, and what users do there

The measurements behind `plan-streamline-build-flows.md`. Counts only; no
user content.

## Source and method

- **Source.** The production analytics transcript lake: redacted transcripts
  from workspaces on the explorer plan, 2026-09-09 to 2026-12-07. Message
  text is kept after scrubbing; tool names are kept; tool inputs and outputs
  are dropped.
- **Which chats.** A chat is included when the agent loaded one of the flow
  skills. Skill loads are only visible for the Claude harness, so every chat
  here is a Claude chat.
- **Unit.** A *stop* is a point where the agent ended its turn and the user
  had to come back. Each stop was labelled with the kind of gate, what the
  user did next, and whether the agent needed the reply.
- **Scoring.** Model readers (Opus) scored every chat against a written
  rubric. The "bare go-ahead" label was checked against a text pattern on the
  actual replies: of 200 stops the readers called bare, 112 matched the
  pattern and most of the other 88 were longer phrasings of the same thing; a
  few carried a small choice, so bare rates are slightly high.
- **Four passes.**
  1. New-thing flows (`do-something-new`, `fetch-process-show`, `build-app`):
     272 chats, 124 accounts, 1,722 stops, the first 12 user turns of each
     chat.
  2. Final approvals from background passes: every one that reached a chat,
     read directly (71, from 24 accounts).
  3. Changes to an existing app (`update-app`): 269 requests, 76 accounts,
     four user turns each.
  4. The careful flow for the workspace's own desktop and chat: 33 changes,
     24 accounts, up to ten user turns each, with stage timestamps.

## New-thing flows: every gate

Share of stops by what the user did next. "Needed" is how many replies
carried something the agent could not have defaulted.

| Gate                           | Stops | Chats | Bare go-ahead | Approval plus info | Answered questions | Asked for changes | Something else | Pushback or confusion | Never replied | Needed |
| ------------------------------ | ----- | ----- | ------------- | ------------------ | ------------------ | ----------------- | -------------- | --------------------- | ------------- | ------ |
| Plan approval                  | 234   | 152   | 26%           | 28%                | 16%                | 10%               | 11%            | 3%                    | 5%            | 22     |
| Clarifying questions           | 168   | 114   | 3%            | 3%                 | 52%                | 2%                | 14%            | 6%                    | 20%           | 48     |
| Data sample confirmation       | 80    | 57    | 21%           | 34%                | 10%                | 12%               | 6%             | 12%                   | 2%            | 1      |
| Sketch confirmation            | 409   | 178   | 13%           | 10%                | 2%                 | 52%               | 10%            | 4%                    | 9%            | n/a    |
| Working-app confirmation       | 249   | 123   | 6%            | 7%                 | 2%                 | 45%               | 16%            | 8%                    | 16%           | n/a    |
| Next piece                     | 88    | 53    | 12%           | 10%                | 8%                 | 14%               | 39%            | 6%                    | 11%           | 0      |
| Cost approval                  | 21    | 13    | 29%           | 0%                 | 5%                 | 14%               | 29%            | 5%                    | 19%           | 1      |
| Access (card, sign-in, upload) | 115   | 57    | 2%            | 3%                 | 8%                 | 8%                | 15%            | 30%                   | 7%            | 9      |

In the access row, a further 28% of replies were the user simply doing the
thing asked.

How long the user took to reply:

| Gate                     | Median | 75th percentile | 90th percentile |
| ------------------------ | ------ | --------------- | --------------- |
| Plan approval            | 85 s   | 6 min           | 35 min          |
| Clarifying questions     | 77 s   | 6 min           | 15 min          |
| Data sample confirmation | 2 min  | 6 min           | 38 min          |
| Sketch confirmation      | 3 min  | 10 min          | 87 min          |
| Working-app confirmation | 6 min  | 40 min          | 13.7 h          |

### Plan approval

- 234 stops in 152 of 272 chats; 45 chats had two or more.
- 61 bare go-aheads. 104 replies carried information the agent could have
  defaulted or taken later on a concrete result. 22 carried something it
  needed, nearly all "which account, folder or file", from 16 of 90 accounts.
- 11 chats ended at a plan stop.

### Clarifying questions

- 93 of 168 were answered. Of the answers, 48 were needed and 50 were not.
- 33 never got a reply. For the New Tab "Build a new app" starter prompt, 20
  of 41 chats ended at the agent's first question.

### Before the first thing to look at

- Stops before the first artifact: none in 98 chats, one in 79, two in 26,
  three or more in 28. 41 chats never reached one in what was read.
- Minutes from the ask to the first artifact: median 8, 75th percentile 18,
  90th 42. With no stop first the median was 6; with one or more it was 10.

### Data sample confirmation

- The sample was pasted into the chat in 61 chats.
- What the user's reply changed, over 80 stops: nothing in 36; a feature or
  scope request in 21; the data in 13.
- Of those 13, about 3 corrected data that was actually wrong. The other 10
  were filter rules and choices (leave out one kind of record, use a
  different time window).
- Of 44 replies that carried information, 1 was needed before going on.

### Sketch confirmation

- First reply to a first sketch, over 178 chats: 79 asked for changes, 42
  approved (23 bare), 23 talked about something else, 20 never replied, 10
  pushed back or were confused.
- What sketch replies changed, over 409: nothing in 113; a feature in 109;
  layout in 63; colors, fonts or wording in 56; content in 19; what the app
  stores or who shares it in 7.
- Of 126 chats that reached a sketch and were read to their end, 67 got a
  working version. 41 ended with the sketch still waiting for an explicit
  confirmation.
- 30 chats had four or more sketch rounds; 13 of them reached a working
  version in what was read.

### Working-app confirmation and hardening

- 13% of "is the working app right?" stops got an explicit yes.
- Of 247 chats that loaded `build-app`, 40 later started the hardening pass.
  Of 63 that loaded `fetch-process-show`, 19 did.

### Sketches, by kind of app

The same 272 chats, cut by what was asked for. "All" also holds 18 chats of
other kinds (a change to an existing app, a fetch with no app), so it is more
than the two columns' sum.

|                                     | App only | App over fetched data | All |
| ----------------------------------- | -------- | --------------------- | --- |
| Chats                               | 143      | 111                   | 272 |
| Reached a sketch                    | 103      | 77                    | 186 |
| Got a working app                   | 55       | 50                    | 111 |
| Ended with the sketch still waiting | 31       | 11                    | 42  |
| First sketch never got a reply      | 17       | 3                     | 20  |

"Ended with the sketch still waiting" is a chat that reached a sketch, got no
working app, and whose last stop in what was read was a sketch confirmation.

How often feedback changed what the app stores or who shares it, in chats
with a stop of each kind:

|                                         | App only | App over fetched data | All |
| --------------------------------------- | -------- | --------------------- | --- |
| Chats with a sketch stop                | 101      | 71                    | 178 |
| ...where a sketch reply changed it      | 3        | 3                     | 6   |
| Chats with a working-app stop           | 62       | 51                    | 123 |
| ...where a working-app reply changed it | 4        | 0                     | 5   |

How fast the first reply to a first sketch arrives, over the chats that
replied:

|                 | App only (84) | App over fetched data (68) | All (158) |
| --------------- | ------------- | -------------------------- | --------- |
| 25th percentile | 67 s          | 78 s                       | 69 s      |
| Median          | 4 min         | 3 min                      | 3 min     |
| 75th percentile | 10 min        | 7 min                      | 8 min     |

## Final approvals from background passes

- 71 reached a chat: 32 from update passes, 31 from crystallize, 8 from heal.
- What came next: a user reply in 51; another automatic event first in 14;
  the chat ended in 6.
- No reply rejected the finished work. About half were a bare yes; most of
  the rest were a yes with a follow-up request, or a new request that did not
  answer the question. One user was unsure they needed a robustness change
  the worker had added.
- Time to reply: median 11 minutes, 75th percentile 3.4 hours, longest
  several weeks.
- Several approvals carried a decision the worker had parked for the user.
  Those decisions were reversible policy choices.

### Outline approvals

- 24 reached a lead, from 16 accounts.
- The lead answered 6 itself and took 18 to the user. Of those 18, 14 got a
  reply and 4 never did. About 7 of the 18 carried a spend estimate.
- On the worker's side, 10 replies to an outline could be read. None was a
  bare approval:
  - 3 or 4 carried a correction the lead made on its own. Two of those
    stopped the worker from deleting or trimming old records, citing the
    user's standing rule; one told it how the app would read the output.
  - 3 answered questions the worker had asked.
  - The rest passed on new requirements from the user.

Pipeline passes started from a fetch (19):

| Milestone            | Median  | 75th percentile |
| -------------------- | ------- | --------------- |
| First usable version | 16 min  | 31 min          |
| Final approval asked | 25 min  | 38 min          |
| Done                 | 136 min | 9 h             |

App passes (23), which have no approval: first usable version at a median 12
minutes, done at a median 26.

## Changes to an existing app

269 requests.

| How it was handled               | Requests |
| -------------------------------- | -------- |
| Applied straight to the live app | 204      |
| Preview first                    | 49       |
| Asked a question first           | 9        |
| Not done                         | 7        |

### Applied live (204)

| First reaction              | Count |
| --------------------------- | ----- |
| Accepted                    | 63    |
| Moved on to something else  | 54    |
| Asked for a refinement      | 37    |
| Never replied               | 20    |
| Cut off before any reaction | 21    |
| Reported something broken   | 5     |
| Wrong direction             | 3     |
| Wanted the old version back | 1     |

- Three of the four taste misses (wrong direction, wanted it back) were look
  changes. Of 18 look-only changes applied live, 3 missed.
- All five breakages were bugs a preview would have had too.
- No case of something the user relied on being changed against their
  wishes. One user lost data, from two open copies of an app overwriting each
  other.
- Among the 13 troubled cases, a preview would have caught the problem in 1,
  possibly 3.
- New capabilities that needed backend work: 74 applied live, 9 previewed.
  Of the 74, 1 was the wrong direction and 4 hit bugs.

### Preview first (49)

- Rounds: one in 28, two in 8, three in 8, four in 5 (the window ended at
  four user turns).
- Outcome: confirmed and built in 21; built after feedback with no explicit
  yes in 1; abandoned in 3; still open when the window ended in 24.
- The preview caught something costly in 6: five where the user wanted
  something basically different, one where it exposed a data problem.
- About 30 of the 49 were changes to the workspace's own desktop and chat,
  measured separately below.

## The careful flow for the desktop and chat

33 changes: 12 look-only, 19 features, 2 fixes.

| Outcome                                   | Count |
| ----------------------------------------- | ----- |
| Went live                                 | 13    |
| Abandoned in the preview                  | 11    |
| Rolled back by the user after going live  | 2     |
| Rolled itself back during the switch-over | 1     |
| Approved, still waiting on checks         | 2     |
| Approved, then dropped                    | 1     |
| Still in the preview loop                 | 1     |
| Went live with no preview                 | 2     |

| Stage                     | Median | 75th percentile | 90th percentile |
| ------------------------- | ------ | --------------- | --------------- |
| Request to first preview  | 11 min | 24 min          | 3.7 h           |
| First preview to approval | 9 min  | 24 min          | 4.1 h           |
| Approval to live          | 59 min | 2.1 h           | 15.7 h          |
| Request to live           | 2.5 h  | 5.1 h           | 22.6 h          |

- The wait after approval is the background checks running before the apply.
- Delays named in the chats: checks of 20 to 105 minutes; the workspace
  running out of memory during builds, checks or the switch-over; another
  chat holding the desktop or chat for editing.
- 9 of 33 users asked whether it was stuck or how long it would take.
- The agent asked for approval a median of twice per change, and up to seven
  times.
- The preview caught something that mattered in 7; in 18 it did not.

## Timings on a dev workspace

Measured on an idle dev workspace (gVisor, 4 CPUs, 23 user-built apps) with
the chat and the worker on Opus 5.5. These are a handful of runs, not a
distribution.

### Launching a worker

`create_worker.py launch`, three runs each, before and after the
worker-launch speed work; seconds, median (range).

| Phase                                                | Before                  | After                   |
| ---------------------------------------------------- | ----------------------- | ----------------------- |
| Launcher start, clean-tree check and `mngr` start-up | 5.9 (5.9 to 6.0)        | 2.8 (2.8 to 3.1)        |
| Create the git worktree                              | 1.9 (1.8 to 2.0)        | 1.6 (1.6 to 1.7)        |
| Link the venvs                                       | 0.5 (0.4 to 0.6)        | 0.5 (0.4 to 1.2)        |
| Root `uv sync`                                       | 20.9 (19.9 to 22.5)     | 3.6 (3.5 to 3.8)        |
| Rest of provisioning                                 | 24.9 (23.0 to 25.3)     | 0.4 (0.3 to 0.7)        |
| Start the agent                                      | 2.6 (2.4 to 2.6)        | 2.9 (2.6 to 3.4)        |
| Agent up to task delivered                           | 9.2 (8.6 to 9.9)        | 4.9 (4.9 to 5.1)        |
| **Total**                                            | **65.7 (64.9 to 66.4)** | **17.1 (17.1 to 17.5)** |

With 40 chats working in the same workspace, the same launch took 51 to 102
seconds before the speed work (six runs).

### A backend-only worker

A worker given four JSON routes and file storage for a small list app, which
checks them once and reports.

|                                                    | Before             | After             |
| -------------------------------------------------- | ------------------ | ----------------- |
| Worker's first tool call, after the launch returns | -0.1 to +0.5 s     | +0.1 to +0.5 s    |
| Launch returns to `done` report                    | 113 s (80 to 311)  | 124 s (77 to 162) |
| Launch starts to `done` report                     | 177 s (145 to 377) | 141 s (95 to 179) |

- In an earlier single run, before the speed work, the worker's first edit
  came 35 seconds after it started and its code was done, with the app's
  existing tests passing, at about one minute. Its report came at 3 minutes
  49 seconds: 130 of those seconds were one check of its own, written by
  hand, that hung. Launch start to report was 4 minutes 50 seconds.
- The slowest "before" run above lost about 240 seconds the same way. With
  the private instance, the check took 11 to 25 seconds.
- Three runs do not separate the worker's own time before and after.

### A lead building the whole app

One run each, the same small list app, after "Looks good, build it" on its
sketch: backend, page wiring, a check, and the window opened.

|           | Real app on screen | Turn ended   |
| --------- | ------------------ | ------------ |
| Opus 5.5  | about 70 s         | 92 s         |
| Haiku 5.5 | 67 s               | not recorded |

A fresh Opus chat took 99 seconds from the ask to the sketch on screen, with
the scaffold committed at 31 seconds.

### The whole flow, with a worker behind the sketch

Nine asks in one newly created dev workspace, one run each, the chat and the
worker on Opus 5.5, as the branch stood when each ran. Times are from the ask.
The worker's first action came 48 to 89 seconds after the ask, before the
sketch, in every run that started one.

| Ask                                        | What happened after the sketch                       | Sketch on screen | Real app on screen                                           |
| ------------------------------------------ | ---------------------------------------------------- | ---------------- | ------------------------------------------------------------ |
| Habit tracker                              | No reply                                             | 96 s             | 4 min 25 s                                                   |
| Packing checklist                          | No reply                                             | 130 s            | 6 min 2 s                                                    |
| Reading list                               | A reply adding a stored field, sent to the worker    | 118 s            | 6 min 1 s                                                    |
| Tip calculator                             | "Looks good" 21 seconds after the sketch             | 109 s            | 3 min 36 s                                                   |
| Hacker News dashboard with summaries       | Held on the spend question                           | 128 s            | Ready at 9 min 8 s; on screen 9.6 s after "Use the real app" |
| Workout log, then "a meal planner instead" | Build dropped, a new one started                     | 117 s            | 8 min 34 s (6 min 19 s from the redirect)                    |
| Houseplant tracker                         | "Never mind"                                         | about 193 s      | Dropped: nothing left behind                                 |
| Sleep tracker                              | A reply changing the main screen, sent to the worker | about 172 s      | 8 min 8 s                                                    |

The ninth ask named something the workspace already had, so the chat changed
that app behind a preview instead.

- The sketch arrives about as fast as before (99 seconds for a chat with no
  worker, above), with the worker launched first.
- A chat that builds the whole app itself after a yes had it on screen about
  70 seconds later. With a worker the real app arrives 2 to 4 minutes after
  the sketch when the user says nothing: the worker's report came 1.5 to 3
  minutes after the sketch, and the join, the check and the swap took another
  1 to 2. What the worker buys is that the app arrives without the yes, not
  that it arrives sooner after one.
- The last two rows ran while a hardening worker from an earlier run was
  working in the same workspace.
- Replacing the worker (`relaunch`) never ran: one redirect was to another app
  altogether, and the chat judged the other a change the worker could take.
- No run was made on main in the same workspace, so there is no before and
  after from one machine, and the dashboard has one run.

### Where the time went after the worker's commit

Read from the per-agent transcripts of the same runs (each tool call's
duration, and the model's time before it). Seconds from the ask:

| Ask                                       | Sketch on screen | Backend committed                   | Worker's `done` | Real app on screen |
| ----------------------------------------- | ---------------- | ----------------------------------- | --------------- | ------------------ |
| Habit tracker, no reply                   | 96               | 149                                 | 180             | 265                |
| Packing checklist, no reply               | 130              | 185                                 | 229             | 362                |
| Reading list, a field added at 150        | 118              | 130 (230 with the field)            | 239             | 361                |
| Tip calculator, "Looks good" at 141       | 109              | 109 (145 after its own check's fix) | 164             | 229                |
| Sleep tracker, main screen changed at 204 | 163              | 194                                 | 302             | 479                |

The worker's code was committed within about a minute of the sketch
appearing. The real app then took another 2 to 5 minutes. The join alone, from
the lead being woken to the swap, took 78 to 124 seconds and holds no backend
work, against about 70 seconds for a lead building the whole app itself.

The fastest run (habit tracker, 265 seconds) breaks down as:

| Seconds | What                                                                                                                                                                                 |
| ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 36      | Before the worker's launch could start: guides and progress steps 10, the contract 8, the icon 9, scaffold and commit 8                                                              |
| 19      | Launching the worker                                                                                                                                                                 |
| 28      | The worker reading its guides, the scaffold and the SDK's source, and filling the app's venv                                                                                         |
| 66      | Writing storage and routes, with one type-check fix                                                                                                                                  |
| 31      | The worker's own check and its report                                                                                                                                                |
| 8       | Before the lead's wait picked the report up                                                                                                                                          |
| 78      | The join: the page rewritten against the real routes 21, a private-copy check with a hand-written script 18, `go-real` 17, guide reads, the side checkout and recording the check 22 |

Meanwhile the lead sat idle for 87 seconds between showing the sketch and the
report arriving. Across the runs:

- **The lead idled, then wired the page after `done`.** Early wiring was
  allowed only once the user had accepted the sketch. With no reply the lead
  waited 87 to 103 seconds, then spent 14 to 41 on the wiring.
- **The page was written twice.** The sketch's script (7 to 12 KB) was
  rewritten against the routes at the join: 20 to 35 seconds of generation,
  and 60 in the sleep tracker run, where the sketch was redrawn first.
- **Three checks ran in series.** The worker's on a private copy (15 to 30
  seconds), the lead's on another private copy with a browser script written
  each time (18 to 65, and the script broke in 4 of the 9 runs), and
  `go-real`'s restart, which failed once on a marker a script draws.
- **`go-real` held the lead for 17 to 29 seconds**, about 10 of them removing
  the worker after the app's window was already open.
- **The report.** Writing `done` took 9 to 23 seconds and the wait added 3 to 10.
- **The worker started late and cold.** It could not launch until the
  contract and the icon were written (18 to 25 seconds), launching took 16 to
  19 (29 to 43 with another worker running), and it read for 23 to 40 before
  its first line of code.

So none of the gap was the cost of coordinating two agents as such. What that
needs (a contract, one launch, one merge and one check) comes to well under a
minute, against a minute or more of backend writing moved off the lead.

### The join made mechanical

What was changed in answer (MIND-967), in the order the list above gives:

- The sketch's page is the real page. It calls the contract's routes, and a
  sketch-only script answers them from made-up data, so nothing is rewired.
- The contract states each route's status and the shape it answers, and the
  worker builds it to the letter. In the first two live runs of this both
  workers reported no departures; five of six had reported some before.
- One command merges the worker's branch into the live checkout, deletes the
  sketch's scripts, restarts the app and checks that its page loads with no
  script error and no failed request, putting the sketch back when it does
  not. The side checkout and the lead's own check are gone.
- A report is handed over within a second of landing, and each contract
  change names the report that covers it, so an earlier `done` is never taken
  for one.
- The worker is launched as soon as the app has a name, before the icon, the
  scaffold and the contract, and reads its guides meanwhile.

### Before and after, on one workspace

Measured on 2026-12-11 in one dev workspace (4 vCPU, 7.5 GiB) baked from
`main`, with three asks (a habit tracker, a packing checklist, a tip
calculator), one run at a time, each lead and worker on Claude Opus 5.5.
"Worker" is the bare ask, with no reply. "Alone" is the same ask with "Show me
a sketch first, before you build anything", answered "Looks good." about 11
seconds after the sketch turn ended, which the lead then builds with no
worker. The real app's window time is the shell's log line for the open.
Medians (range), in seconds from the ask:

|                         | `main`, worker (n=9) | `main`, alone (n=9) | Changed, worker (n=9) | Changed, alone (n=3) |
| ----------------------- | -------------------- | ------------------- | --------------------- | -------------------- |
| Sketch on screen        | 96                   | 92                  | 105                   | 101                  |
| Real app's window opens | 256 (199 to 329)     | 242 (194 to 410)    | 164 (134 to 225)      | 185 (182 to 226)     |
| Turn ends               | 282                  | 259                 | 193                   | 200                  |

Where the worker flow's 92 seconds went:

- **The join.** From the lead being woken by `done` to `go-real` being called
  fell from 69 seconds to 8. No lead wrote a check of its own, and every
  `go-real` passed on its first call.
- **The worker's start.** Its task arrives 27 seconds after the ask, down from
  46, and its `done` is sent at 146, down from 183. All nine workers reported
  no departures from the contract.
- **The lead's idle time** between the sketch and `done` fell from 69 seconds
  to 24.

What got slower:

- **The sketch is about 9 seconds later.** `start` takes about 11 seconds
  against 4, because the scaffolded app takes 6 to 8 seconds to come up when
  it starts as the worker is being created (3 when `start` runs later). That
  reads as the two competing for the workspace's CPUs; it was not profiled.
- **`go-real` opens the window about 9 seconds after it is called**, against
  3: it now restarts the app and checks its page first.

What a first round of these runs showed, and what was changed for the second
(the numbers above are the second):

- Four of twelve leads tried the real app out after the swap by writing
  records to it. The guides and `go-real`'s own output now say not to, and a
  lead building alone calls its routes on a private instance before the swap
  (4 to 7 seconds). In the second round none of twelve made any request to the
  live app after the swap.
- A worker stopped a copy of the app it had started by hand with `pkill -f`
  on the app's name, which also killed the live app and the lead's wait, so
  the lead was never woken. The shared guide for a private instance now says
  it is stopped with `preview_app.py down` and never by name, and gives a way
  to call a route over fetched records with no server. No by-name kill and no
  hand-started copy appeared in the second round, a dashboard build outside
  the timed runs included.
- `create_worker.py reply` ran `mngr list` after every send (about 6 seconds
  of `start`). It no longer does for a worker the chat app shows running.

The baseline and the changed runs used different Claude accounts on the same
plan, since the first reached its weekly limit between them.

## Caveats

- **One harness.** Only Claude chats are identifiable. Other harnesses may
  behave differently.
- **Judgement, not measurement.** "Needed", "would a preview have helped" and
  "earned its keep" are a model's reading of each exchange.
- **Windows.** Chats were read to a fixed number of user turns. Later gates in
  long chats are under-counted, and "still open" outcomes are not failures.
- **Who the users are.** Staff accounts cannot be separated from outside
  users. 23 of the 272 chats looked like product testing.
- **The skills changed over the period.** Every `build-app` load in the data
  told the agent to propose a plan and wait, which the current `build-app`
  no longer does.
- **Small samples.** The cost-approval, heal and careful-flow numbers rest on
  a few dozen cases each.
