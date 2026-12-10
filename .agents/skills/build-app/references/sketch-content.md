# What a UI sketch holds

A sketch is the mock step 4 serves: a throwaway page of the scaffolded app,
shown only inside the mock frame, for the user to judge the look and feel.

- **A page, not a picture.** Never draw the screen as an image (an SVG, a PNG,
  a generated image) in place of the page: a picture cannot be clicked, so it
  shows none of the interactions the user is judging, and it is thrown away
  instead of growing into the real page. Only when the user asks for images,
  show them in the chat (the `show-files-in-chat` skill) and loop on them like
  any mock; once they confirm a look, build the served mock from it and show
  that.
- **No backend**: no real fetching, no persistence, no backend logic. Render
  the confirmed `sample.json` if you were handed one; otherwise placeholder
  data covering the shapes the real app will show, including an empty state
  and a busy or overflowing one.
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
- **Still mostly frontend when feedback asks for a feature.** Show how it would
  look and roughly work, and confirm the user is happy with that before the
  heavy backend work.

## What to tell the user

The frame says nothing about what is real, so the message that shows a round
does: one plain sentence in the user's terms naming whether the content is made
up or a sample of their real data (and how much of it), and which controls are
not built ("Showing 20 of your emails as a sample; refresh and archive aren't
built yet.").
