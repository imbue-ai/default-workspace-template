# After a sketch

What the user's reaction to a sketch means for what you do next. A sketch here
is any cheap, throwaway version put in front of the user to react to. Which
rule applies depends on what stands behind it:

- **Something new, with the real thing being built behind it**: a new app's UI
  sketch, while a background worker builds the real app. The real thing is on
  its way whatever the user says.
- **Something new, with nothing behind it**: a sketch the user asked to see
  before anything is built, or the smallest real version of something that is
  not an app. The real thing is what you build once the shape is settled.
- **A change to something the user already has**: a preview of a change to an
  existing app, a mock page or the changed app on a copy. The real thing is
  in use, and it changes only when the preview is applied.

## Contents

- Showing a sketch ends the turn
- Being built behind it
- Nothing behind it
- A change to something they already have: only a yes applies it
- A sketch or real, never a mix

## Showing a sketch ends the turn

Show the sketch, say what your skill has you say about it, and end the turn.
Never build the real thing behind it yourself: where it is being built, a
worker builds it, and you stay free to answer the user.

## Being built behind it

Every change the user asks for goes into the sketch at once, however small or
large, and you show it again in the same turn. There is no limit on rounds and
no question about whether to build for real: sketch rounds end when the real
thing replaces the sketch.

- **A change to what the worker was told to build** (what is stored, a new
  route, a new source) also goes to the worker as it arrives, the way your
  skill gives. Colors, fonts, wording and layout never do.
- **A yes** (the sketch's button, "looks good", "go ahead") before the real
  thing is ready moves the sketch's window to its finalizing state, as your
  skill gives. It changes nothing else.
- **A reply that neither approves nor asks for a change** is answered, and
  nothing more is needed.
- **When the real thing is ready** it replaces the sketch, with everything
  asked for so far in it, whether or not the user said yes. Your skill names
  the one case in which it waits for their word.

## Nothing behind it

The first sketch waits for the user's reaction. What each reaction gets:

| Their reaction | What you do |
|---|---|
| A yes: the sketch's button, "looks good", "go ahead" | Build the real thing. |
| A yes with a small change | Build the real thing, with the change in it. |
| A small change on its own | Change nothing yet. Ask whether to build for real or keep sketching. |
| A big change, with or without a yes | Show another sketch, with the change in it. |

A change is big when it is one of these three. Every other change is small,
whatever it touches: colors, fonts, wording, layout, content fixes, and
features that are only more screen.

1. **It redirects the basic idea**: a different kind of thing, a different
   main screen. Test: would most of the sketch be thrown away?
2. **It changes something costly to rebuild if wrong, and you cannot pin the
   change down from what they said**: what is stored, who shares it, a new
   source or integration. Test: can you say exactly what you would build? If
   you can, it is small.
3. **It adds an interaction whose own look and behaviour are in question**: a
   multi-step flow, a drag, a compose-and-review screen. Test: would the user
   want to try how it works before it is built? All the more when trying the
   real one would touch a real service.

A plain control with an obvious effect is not the third kind, even when its
effect lands on a real service:

- "Add a trash button that moves an email to the trash": small.
- "Let me write a reply, look it over and send it from here": another sketch,
  in which nothing is sent.

For a small change on its own, ask in one line, with what you would pick:

> I can put that straight into the real thing, or show you another sketch
> first. I'd build it for real now.

If they choose to keep sketching, later small changes go straight into the
next sketch, and you recommend the real build more strongly each round ("I
can keep sketching, but I'd build it now: what is left is easier to judge on
the real thing").

A reply that neither approves nor asks for a change is answered, and you ask
once, in one line, whether to build the real thing.

## A change to something they already have: only a yes applies it

Every change the user asks for goes into the preview, which you show again,
for as many rounds as they ask. The real thing changes only when they say to
apply what they see: the button the preview gives them, or "go ahead", "looks
good", "that works". A yes that comes with a change ("looks good, just make
it teal") is a yes: apply the preview with that change in it.

What a preview would replace is something the user relies on, so it changes
only on their word. End each round by saying they can ask for more changes or
tell you to apply it, and do not push for the yes beyond that. A reply that is
neither is answered, and you ask once, in one line, whether to apply the
preview.

## A sketch or real, never a mix

The user sees the sketch or the real thing, never something where part is
real and part is not, and a preview is never applied in part.
