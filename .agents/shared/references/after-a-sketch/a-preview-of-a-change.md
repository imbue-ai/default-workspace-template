# After a preview of a change to something the user already has

What the user's reaction means when you have shown a preview of a change to
an existing app: a mock page, or the changed app on a copy. The real thing is
in use, and it changes only when the preview is applied.

Show the preview, say what your skill has you say about it, and end the turn.

Every change the user asks for goes into the preview, which you show again,
for as many rounds as they ask. The real thing changes only when they say to
apply what they see: the button the preview gives them, or "go ahead", "looks
good", "that works". A yes that comes with a change ("looks good, just make
it teal") is a yes: apply the preview with that change in it.

Build each round, and the change a yes applies, as your skill's steps say,
yourself. A build too big for the chat goes to a background worker (the
`launch-task` skill), and the user should not wait longer for it: the worker
shows each round as soon as it works and runs its tests afterwards.

What a preview would replace is something the user relies on, so it changes
only on their word. End each round by saying they can ask for more changes or
tell you to apply it, and do not push for the yes beyond that. A reply that is
neither is answered, and you ask once, in one line, whether to apply the
preview.

A preview is never applied in part.
