# Stopping for the user

When to end your turn and wait for the user before they have seen any result
of what they asked for, and what to do in place of every other stop. It holds
for any flow that makes or changes something.

## The five reasons to stop

Stop and wait only for one of these:

- **Access only the user can grant**: a permission card, a sign-in, a key, a
  file to upload. "I need to read your Gmail for this. Approve the card and
  I'll carry on."
- **Which account or source**, when several are plausible and the result
  changes with which one you use. Using all of them is a choice too, not a
  way around asking, unless the ask implies all of them. "You have a work
  calendar and a personal one connected. Which is this for?"
- **Spend, or a long metered run**, worded as the `use-ai-integration` skill's
  "Cost and usage limits" says. "Summarizing all 2,000 would take 20 minutes
  and use some of your plan's usage limits. All of them, or just the last
  month?"
- **Anything outward-facing or destructive on the user's real accounts**:
  sending, posting, deleting, changing what other people see. "This archives
  340 emails in your inbox. OK to do that?"
- **An ask whose core is ambiguous**: you cannot name a sensible default
  reading of it. "Is this for the hours you worked, or the hours you billed?"

Nothing else stops you. There is no "here is the plan, go ahead?": a plan is
not the user's to approve, and what they have to say about one they say better
about a result they can see.

A spend estimate can arrive after the first result too: from a worker that is
building the real thing while the user looks at a sketch. Ask it at once, as
its own question, and do not save it until they have answered the sketch.

## Everything else is a stated assumption

For each choice the user has not constrained, take the simplest conventional
default and keep going: for the one person you are talking to and the data at
hand, unless the ask clearly implies more.

These are never a reason to stop: whether it is still there tomorrow, how it
refreshes, one user or several, what it is called, how it looks.

An assumption is a choice the user can overturn, so word it as your choice
and invite the correction: "Building this for just you. Say if that's wrong."
A line that only describes the work ("The sketch uses five example habits")
does not tell them it is theirs to change.

Say your assumptions twice:

- **Before you start working, in one line**, so a correction can land while
  you work:

  > Building this for just you, starting empty. Say if that's wrong.

  Say it before you start your first progress step (its `tk start`); the
  steps may already be declared, since words before a step starts are always
  shown. When a quick check has to come first (whether the task can be done,
  how to reach the data), say it after the check's last command, before the
  call that closes its step. Never say it with more of a step's work after
  it, where it folds away unread.

- **With the first result, again**: the ones that shaped what the user is
  looking at, three at most.

## Wording a blocking question

One question, in the user's terms (`user-facing-language.md`). Say what
depends on the answer for them, and the answer you would pick:

> Should this show your work calendar or your personal one? It will only
> show the one you pick. I'd use the work one.

Never ask it in technical terms ("which calendar ID should I query?"), and
never ask two at once: a second question that still matters after the first
answer is asked then.
