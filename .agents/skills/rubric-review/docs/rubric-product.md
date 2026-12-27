# Product rubric

Are the right features present, do they make sense, and do they add up to a
coherent product that solves the stated job? State the **job** first, in the
user's words, then score against it.

## How to run it

Drive every feature in a real browser (add, edit, filter, remove, open, copy).
Prefer an isolated data directory or instance so the review never touches live
data.

## Criteria

| # | Criterion | What "5" means |
|---|---|---|
| P0 | Positioning fit | The product matches the user's *actual* job, not an adjacent one you assumed. |
| P1 | Primary focus | The section or flow that serves the core job is unmistakably the hero. |
| P2 | Core action friction | The main thing a user does (add / send / find) is fast and obvious. |
| P3 | Findability | At scale, a user can locate one item fast (search / filter / tags). |
| P4 | Organizing | Items can be labelled or grouped, and edited after the fact. |
| P5 | Job outcome | The product actually delivers the promised outcome, end to end. |
| P6 | Honesty of data | Real data is shown as real; nothing invented or padded. |
| P7 | Raw / source surfacing | The user can always reach the underlying record in its native form. |
| P8 | Coherent whole | The parts reinforce one job rather than sprawling across several. |
| P9 | States | Empty, no-match, and error states are designed as direction, not mood. |
| P10 | Deferrals named | Anything cut is flagged (not silently dropped), with a reason. |

## Defects this rubric has actually caught

- Building the *adjacent* product (an audit / "who can see my stuff" tool) when the real job was convenience ("never lose a link"). P0 is the criterion that matters most and is the easiest to get wrong -- validate the job before polishing features.
- Counting the owner themselves as a "recipient" (present *others* only; mark the owner as "you" in raw details).
- No way to re-organize items after creating them (add edit-in-place).
- A search or validation path that the browser's native input validation masks -- test with input that passes native checks but must fail your server logic.
