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

| Gate | Stops | Chats | Bare go-ahead | Approval plus info | Answered questions | Asked for changes | Something else | Pushback or confusion | Never replied | Needed |
|---|---|---|---|---|---|---|---|---|---|---|
| Plan approval | 234 | 152 | 26% | 28% | 16% | 10% | 11% | 3% | 5% | 22 |
| Clarifying questions | 168 | 114 | 3% | 3% | 52% | 2% | 14% | 6% | 20% | 48 |
| Data sample confirmation | 80 | 57 | 21% | 34% | 10% | 12% | 6% | 12% | 2% | 1 |
| Sketch confirmation | 409 | 178 | 13% | 10% | 2% | 52% | 10% | 4% | 9% | n/a |
| Working-app confirmation | 249 | 123 | 6% | 7% | 2% | 45% | 16% | 8% | 16% | n/a |
| Next piece | 88 | 53 | 12% | 10% | 8% | 14% | 39% | 6% | 11% | 0 |
| Cost approval | 21 | 13 | 29% | 0% | 5% | 14% | 29% | 5% | 19% | 1 |
| Access (card, sign-in, upload) | 115 | 57 | 2% | 3% | 8% | 8% | 15% | 30% | 7% | 9 |

In the access row, a further 28% of replies were the user simply doing the
thing asked.

How long the user took to reply:

| Gate | Median | 75th percentile | 90th percentile |
|---|---|---|---|
| Plan approval | 85 s | 6 min | 35 min |
| Clarifying questions | 77 s | 6 min | 15 min |
| Data sample confirmation | 2 min | 6 min | 38 min |
| Sketch confirmation | 3 min | 10 min | 87 min |
| Working-app confirmation | 6 min | 40 min | 13.7 h |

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

| Milestone | Median | 75th percentile |
|---|---|---|
| First usable version | 16 min | 31 min |
| Final approval asked | 25 min | 38 min |
| Done | 136 min | 9 h |

App passes (23), which have no approval: first usable version at a median 12
minutes, done at a median 26.

## Changes to an existing app

269 requests.

| How it was handled | Requests |
|---|---|
| Applied straight to the live app | 204 |
| Preview first | 49 |
| Asked a question first | 9 |
| Not done | 7 |

### Applied live (204)

| First reaction | Count |
|---|---|
| Accepted | 63 |
| Moved on to something else | 54 |
| Asked for a refinement | 37 |
| Never replied | 20 |
| Cut off before any reaction | 21 |
| Reported something broken | 5 |
| Wrong direction | 3 |
| Wanted the old version back | 1 |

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

| Outcome | Count |
|---|---|
| Went live | 13 |
| Abandoned in the preview | 11 |
| Rolled back by the user after going live | 2 |
| Rolled itself back during the switch-over | 1 |
| Approved, still waiting on checks | 2 |
| Approved, then dropped | 1 |
| Still in the preview loop | 1 |
| Went live with no preview | 2 |

| Stage | Median | 75th percentile | 90th percentile |
|---|---|---|---|
| Request to first preview | 11 min | 24 min | 3.7 h |
| First preview to approval | 9 min | 24 min | 4.1 h |
| Approval to live | 59 min | 2.1 h | 15.7 h |
| Request to live | 2.5 h | 5.1 h | 22.6 h |

- The wait after approval is the background checks running before the apply.
- Delays named in the chats: checks of 20 to 105 minutes; the workspace
  running out of memory during builds, checks or the switch-over; another
  chat holding the desktop or chat for editing.
- 9 of 33 users asked whether it was stuck or how long it would take.
- The agent asked for approval a median of twice per change, and up to seven
  times.
- The preview caught something that mattered in 7; in 18 it did not.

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
