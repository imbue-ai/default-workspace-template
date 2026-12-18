# Writing the night's summary

The user reads the summary in the morning, often in passing. Its job is to
show them at a glance what needs them; the rest is a short account of what
changed. How you found, fixed or checked anything stays with you until they
ask: they can reply in this chat to learn more about anything.

## Contents

- The shape
- Needs you
- Overnight
- What stays out
- If you want
- The notification
- An example

## The shape

```
Good morning. <How many things need you, or that nothing does.>

**Needs you**
1. **<The action or the question>.** <One sentence on why.>

**Overnight**
- <One line per change>

If you want: <one optional offer>.

<The closing line.>
```

- The first line says whether anything needs them: "Two things need you." or
  "Nothing needs you this morning."
- Leave out a part with nothing in it.
- The closing line offers to tell them more about any of it, and to put any
  of it back when "Overnight" holds a change a pass made that they would
  notice: "I can put any of this back, or tell you more about any of it." A
  repair is not offered back.

## Needs you

What cannot move until the user acts or answers, numbered, most urgent
first:

- something only they can do: a sign-in to reconnect, a setting to change, an
  update waiting for their answer;
- a choice that cannot be undone, which you asked instead of making: a merge
  that would remove records, ending a process, restarting something mid-work,
  what to do about a nearly full disk;
- something left for them to decide: a ticket only they can decide, a pass
  stopped and waiting for them to resume it, a switched-off routine that
  something they use still depends on;
- the report for Imbue, when you added to it tonight: what it covers in a few
  words, and whether to send it now.

Each item opens with the action or the question in bold, in their words
("Reconnect GitHub.", "End a leftover chat?"), then at most one sentence on
why it matters to them. Nothing on how you found it or what you tried.

## Overnight

What happened overnight, one line each, at most five lines. For a pass, its
`done` report's `User will notice:` and `Decisions made:` lines say which
kind of line it gets, and `.agents/shared/references/harden-lead.md`
("Telling the user what changed") how to word it, with the offer to put it
back left to the closing line:

- A repair or a pass that changed something the user would notice or relies
  on: what is different now, in their terms ("All replies under your Substack
  posts come through again."). A change they did not ask for says so.
- A choice you made for them that changes what they see or what is kept: the
  choice and the alternative, in the same line ("Your hours report starts
  each week on Monday; say if you'd rather Sunday.").
- A problem still there that they cannot help with (a repair you could not
  make, a pass that failed): what is still wrong, and that you will try
  again when it changes or when they ask.
- Everything that changed nothing they would notice: one shared line naming
  each thing, with "and <n> more" after the first three ("Fixed a small
  problem in your reading app, and made Today, CRM, Decisions and 4 more
  sturdier."). A fix belongs here when they could not have seen the problem
  it fixed: a check that failed and not the app, a cause found before it
  showed.

With more than five lines, fold the least noticeable into the shared line,
but never a change they did not ask for, a choice you made for them or a
problem still there: each keeps its own line, even past five.

## What stays out

The user can ask about any of these:

- how you found, fixed or checked anything, and what a worker did;
- choices that change only how something works inside (how a log is
  trimmed, how long a lookup is cached);
- what you left alone, did not restart or did not add;
- the weekly note, apart from what `repairs.md` ("The weekly note") says
  reaches the summary;
- stale tickets you closed and leftovers you tidied (a repair a ticket led
  to goes in as any repair does);
- what an earlier run did and told.

## If you want

At most one line, for an offer the user can take or leave: something you
would do only with their yes, that nothing needs, such as clearing hundreds
of identical copies something saved. It is not numbered with what needs
them. Never offer to delete records they have nowhere else.

## The notification

One plain sentence, leading with what needs them: "Two things need you:
reconnect GitHub, and whether to end a leftover chat." With nothing needing
them, what changed, in a few words.

## An example

```
Good morning. Three things need you.

**Needs you**
1. **Reconnect GitHub.** Your sign-in expired, so new garden notes can't be published.
2. **Turn your contacts and email review refreshes back on?** They've been off since December 4, so those pages haven't updated since.
3. **End a leftover chat?** Part of "Drafting a reply to your landlord" is still running and holding about 630 MB of memory.

**Overnight**
- All replies under your Substack notes and posts come through again. About two-thirds were being skipped.
- Open loops and the data health check no longer flag normal mornings or switched-off jobs as problems.
- Two Today items about a dentist appointment still point to an email that's gone. Not fixed yet; I'll try again if it changes, or now if you ask.
- Made Today, CRM, Decisions and 4 more sturdier. Nothing about how they work changed.

If you want: I can clear 737 identical copies of your TODO list that piled up (110 MB).

I can tell you more about any of it.
```
