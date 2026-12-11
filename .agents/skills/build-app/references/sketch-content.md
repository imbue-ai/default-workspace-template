# What a UI sketch holds

A sketch is the mock step 4 serves: a throwaway page of the scaffolded app,
shown only inside the mock frame, for the user to react to the look and feel.

- **A page, not a picture.** Never draw the screen as an image (an SVG, a PNG,
  a generated image) in place of the page: a picture cannot be clicked, so it
  shows none of the interactions the user is judging, and it is thrown away
  instead of growing into the real page. Only when the user asks for images,
  show them in the chat (the `show-files-in-chat` skill) and loop on them like
  any mock; once they settle on a look, build the served mock from it and
  show that.
- **No backend**: no real fetching, no persistence, no backend logic, and no
  call to a route of the real app, which the worker is building. Render the
  `sample.json` if you were handed one; otherwise placeholder data in the
  page, covering the shapes the real app will show, including an empty state
  and a busy or overflowing one.
- **Drawn to the contract.** Every field the page shows is one the contract
  names. A field you find missing while drawing is a change to the contract
  (`leading-the-build.md`, beside this file).
- **Every kind of record the ask involves.** A kind with no real example in
  the sample is shown with a made-up one.
- **Working or plainly not built, never half-working.** A sketch that seems to
  work but does not quite is what confuses users. What works:
  - every interaction the user described ("when I click X, Y happens"), built
    in the page over the placeholder data so they can try it;
  - plain in-page interactions: switching tabs, expanding a row, opening a
    menu.

  Every other control is shown but marked `data-not-built` and given no
  behaviour: with the scaffolded page script, the frame labels it "Not built
  yet" while the pointer rests on it, and answers a click on it by the click.
- **Readable on a phone, without a phone design.** The user may open the
  sketch on a phone. Keep the layout fluid: no fixed page width, rows that
  wrap, tables and wide content that scroll inside their own box. One
  `@media (max-width: 500px)` rule for whatever still crowds is enough; do not
  design a separate phone layout unless the user asks for one.
- **Still mostly frontend in a further round.** A feature the user asked for
  is shown the way everything else is: how it would look and roughly work,
  with none of its backend.

## What to tell the user

The frame says nothing about what is real, so the message that presents the
sketch does. It carries, in this order:

1. **What is made up and what is not built yet**: one plain sentence in the
   user's terms naming whether the content is made up or a sample of their
   real data (and how much of it), which kinds of record are made up, and
   which controls are not built ("Showing 20 of your emails as a sample; the
   newsletter is made up, and refresh and archive aren't built yet.").
2. **The assumptions that shaped it**, three at most, worded as your choices.
3. **That the real version is being built**, in one line and in the ask's
   terms: "While you look at this, I'm building the real version; it will
   take this sketch's place when it's ready."
4. **For an app that will be held** (SKILL.md's step 6), that they stay on
   the sketch until they say to switch, and why: "It sends real email, so
   I'll keep you on the sketch until you say to switch."
5. **The one question** `fetch-process-show` handed over when it doubted the
   data's content, in plain words ("I've left out automated emails; that may
   not be what you want. Should they be in?").
6. **The buttons under the sketch**, in one line: "Looks good" when it is
   right, or tell you what to change.

A design-first sketch leaves out 3 and 4: nothing is being built behind it.
A later round says what is not real again only when that has changed.
