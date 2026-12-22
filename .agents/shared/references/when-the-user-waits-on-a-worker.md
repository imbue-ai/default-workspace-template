# When the user waits on a worker

A worker the user is waiting on hands its work over as soon as it does the
job, and finishes the rest in the background. The user should not wait longer
for a change because a worker made it instead of the chat: a chat that makes a
change itself shows it, then starts the tests without waiting for them, and a
worker does the same.

## Show the work at the first commit that does the job

- The worker declares a milestone
  (`.agents/shared/references/worker-reporting.md`, "Milestone reports") at
  the first commit where the work does the job end to end, checked once the way
  the user will use it (for an app, the pages and calls the change touches, on
  a private instance). It declares another at each later commit the user should
  see, each round of their feedback included.
- New tests, review gates and the full test run come after that milestone and
  before `done`. What they find is a follow-up fix, which reaches the user as
  the next milestone.
- The lead handles each milestone as `.agents/shared/references/lead-proxy.md`
  says: merge the pinned commit, refresh the window, tell the user in one line.
- Work shown on a preview, a change the user has not yet said to apply, is the
  exception to the merge: the milestone names the preview that shows it, and
  the lead refreshes that preview and tells the user. It merges once the user
  says to apply what they see.

## Wait for the tests only when they are the point

Hold work back until its tests pass only when both of these are true:

- **The tests are the point.** The work exists to establish that something is
  safe before it lands: an update validated before it replaces the workspace,
  a version checked before others can install it.
- **A failure would do damage a follow-up fix cannot undo**: data the user has
  no other copy of, the workspace's own screen going down, a broken version in
  other people's hands.

Everything else (a new page, a redesign, a fix the user asked for) reaches the
user at its milestone. A test that fails after they have seen the change costs
one more fix; a test run they wait through costs them every round.

## The flows that wait, and why

These hold their work until it is checked, on purpose. Change one to show work
early only once its reason stops being true.

- **`update-self`** replaces the whole workspace with a merged release. An
  unchecked one can break every app, and the chat the user would report it
  from, so its worker validates the release before one atomic apply.
- **`migrate-workspace`** moves the user's apps, data and chats in from another
  workspace. A transfer nobody checked can lose or duplicate what the user has
  no other copy of.
- **`publish-app` and `publish-template`** put a version where other people
  install it. Once it is pushed, a broken version reaches workspaces this one
  cannot fix.
- **A critical app (the shell, the chat, the terminal), in `update-app`'s
  careful flow.** A broken one takes down the screen the user would see the
  error on, so a change lands only through the hardened, health-checked apply.
  The user still sees each round at once, on its preview.

## Writing the task

A task file for a worker the user waits on (the `launch-task` skill) says, in
its success criteria:

- what the first milestone shows, and that it comes before any new test, review
  gate or full test run;
- what `done` adds after it;
- never that every test passes before the first milestone, unless the work is
  one of the flows above.
