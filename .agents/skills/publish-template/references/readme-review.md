# Reviewing a template's README with the user

The published repo's `README.md` is its landing page: the first thing a person
sees on github.com, and what convinces them to boot it. The worker wrote it;
you show it to the user at the publish gate and check it once it is live.

## Contents

- Show the user the README
- Verify the published page

## Show the user the README

The README is a page, so the user reviews it as one. Read `$WT/README.md` and
paste its full text as your chat message: the chat renders markdown, so they
see the headings, the hero and the badge as a page rather than as source. Then
ask whether it reads like a good description of what they built: whether "Why
you care" frames the problem the way they would, whether "How to use it"
matches how they actually use the thing, and whether the "Ideas for making it
yours" are ones they would want an adopter to try.

Two things will not look right in chat; say so up front, so the user does not
report them as faults:

- **The hero image will not appear.** The README points at `template.svg` by a
  relative path, which resolves on GitHub and not in a chat message. It is the
  thumbnail they already saw.
- **The "Open in Imbue Studio" button renders as a link or as nothing.** It is
  an HTML anchor around an image; GitHub shows the button.

**If they say no, rewrite and show them again.** Edit `$WT/README.md` and paste
the new text. Keep the structure: their objection is almost always about the
words, not the shape. The hero, the Open in Imbue Studio call-to-action and its
`MINDS_TEMPLATE_REPO_URL` placeholder must all survive any rewrite: creating
the repo fills the placeholder in, and the pre-push gate blocks a push that
still has it. Keep "Ideas for making it yours" apart from the manifest's
Requirements, and never repeat an item across the two. Loop until they are
happy.

## Verify the published page

The local preview only approximates GitHub; the published page is the real
test. After the push, open the repo's README in the embedded Chromium (drive it
with the `use-browser` skill) and confirm:

- the hero graphic and any screenshots render, with no broken images: a
  relative path that is right in the source tree can still 404 on github.com;
- the **Open in Imbue Studio** badge loads and its link goes to the trampoline
  page on `studio.imbue.com`. The final `imbue-studio://` hop completes only on
  a machine with Studio installed, so do not treat that as a failure;
- the copyable ` /use-template` line names the right repo (its leading space
  is deliberate: a pasted `/...` can be read as a slash command), and every
  other link resolves.

Fix and push again until the live page is clean.
